"""PydanticAI agent definition for Document Assistant."""

import asyncio
import json
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Annotated

from pydantic import Field
from pydantic_ai import Agent, ModelRetry, RunContext
from pydantic_ai.capabilities import ProcessHistory
from pydantic_ai.messages import ModelMessage, ModelRequest, UserPromptPart
from pydantic_ai.models import Model
from pydantic_ai.tools import ToolDefinition

from app.assistant.coverage import (
    answer_gaps,
    asks_about_urgency,
)
from app.assistant.instructions import get_system_instructions
from app.assistant.model import get_llm_model
from app.assistant.schemas import AnswerDraft, CitationItem, Claim, GroundedAnswer
from app.assistant.source_ids import STRIDE, bind_sources, calculation_menu
from app.grounding.dated_rows import dated_rows
from app.issuers import QUOTE_BREAK, asks_for_full_group
from app.logging import get_logger
from app.retrieval.models import RetrievedPassage
from app.retrieval.retriever import Retriever

TURN_REQUEST_LIMIT = 8
TURN_TOOL_LIMIT = 6
MAX_FOLLOWUP_SEARCHES = 2
MAX_SEARCH_CHARS = 12_000
MAX_OUTPUT_TOKENS = 16_384


@dataclass
class DocumentAgentDeps:
    """Dependencies injected into the Document Assistant agent per run."""

    retriever: Retriever
    initial_passages: list[RetrievedPassage] = field(default_factory=list)
    all_retrieved_passages: list[RetrievedPassage] = field(default_factory=list)
    conversation_history: str = ""
    correction_prompt: str = ""
    correction_search: bool = False
    verified_partial: GroundedAnswer | None = None
    stage: str = "generation"
    attempt_model: str = ""
    restart_guidance: str = ""
    question: str = ""
    followup_searches: int = 0
    search_closed: bool = False
    intent: str = "sec_filing_rag"

    @property
    def can_research(self) -> bool:
        return self.intent in {"sec_filing_rag", "sec_filing_rag_inherited"}

    def __post_init__(self) -> None:
        if self.initial_passages and not self.all_retrieved_passages:
            self.all_retrieved_passages = list(self.initial_passages)

    def search_result(self, passages: Sequence[RetrievedPassage]) -> str:
        """Return and register only whole records new to this turn."""
        start = len(self.all_retrieved_passages)
        known = {p.chunk_id for p in self.all_retrieved_passages}
        records = []
        remaining = MAX_SEARCH_CHARS
        for passage in passages:
            if passage.chunk_id in known:
                continue
            record = _source_record(passage, len(self.all_retrieved_passages)+1)
            if len(record) > remaining:
                continue
            records.append(record)
            remaining -= len(record) + 1
            known.add(passage.chunk_id)
            self.all_retrieved_passages.append(passage)
        menu = calculation_menu(self.all_retrieved_passages, self.question, start, min(3500, remaining))
        if menu:
            records.append(menu)
        return "\n".join(records) or "No new excerpts available. Use the existing evidence."


def _room_for_search(ctx: RunContext[DocumentAgentDeps]) -> bool:
    # Estimate one more prompt from reported usage. Keep room for generation
    # and the next search result without making a token-count request.
    limit = ctx.usage_limits.total_tokens_limit if ctx.usage_limits else None
    average = ctx.usage.input_tokens // max(1, ctx.usage.requests)
    reserve = average + MAX_OUTPUT_TOKENS + MAX_SEARCH_CHARS // 3
    if limit is not None and ctx.usage.total_tokens + reserve > limit:
        ctx.deps.search_closed = True
    return not ctx.deps.search_closed


def _excerpt_offsets(text: str) -> dict[str, tuple[int, int]]:
    offsets = {}
    start = 0
    for split in re.finditer(r"\n+|(?<=[.!?])\s+(?=[A-Z])|\Z", text):
        if split.start() > start:
            offsets[f"@{len(offsets) + 1}"] = (start, split.start())
        start = split.end()
    return offsets


def _excerpts(text: str) -> dict[str, str]:
    return {key: text[a:b] for key, (a, b) in _excerpt_offsets(text).items()}


def _select_excerpt(text: str, selector: str) -> str:
    # Slice the original chunk so table spacing and intervening sentences survive.
    offsets = _excerpt_offsets(text)
    first, separator, last = selector.partition("..")
    if not separator:
        last = first
    if first not in offsets or last not in offsets:
        return ""
    return text[offsets[first][0]:offsets[last][1]]


def _complete_extract(
    claim: Claim, citation: CitationItem, passage: RetrievedPassage
) -> Claim:
    """Restore only verbatim, uniquely located extracts, before normal validation."""
    text = claim.text.strip()
    source = passage.text
    # Restore the filing's exact causal sentence only when the connector
    # is the sole difference. Publication still verifies the full sentence.
    if not passage.is_table and text.count(" due to ") == 1:
        original = text.replace(" due to ", " driven by the impact of ")
        if original in citation.snippet and source.count(original) == 1:
            return claim.model_copy(update={"text": original})
    if text not in citation.snippet or source.count(text) != 1:
        return claim
    if (
        passage.is_table
        and "|" in text
        and re.search(r"\d", text)
        and not text.startswith("|")
    ):
        # A model can copy the first cells of a Markdown row without its
        # outer delimiters. Require the exact row label and complete cells.
        prefix, _, tail = source.partition(text)
        if (
            not prefix.endswith("| ")
            or not tail.startswith(" |")
            or not re.fullmatch(r"[\w &(),./-]+", text.split("|", 1)[0])
        ):
            return claim
        rest = re.split(r"(?<=\|)\s+(?=\|)|\n", tail, maxsplit=1)[0]
        if not re.fullmatch(r" \|(?: [($€£¥+−\d.,%)-]+ \|)*", rest):
            return claim
        completed = "| " + text + rest
    elif re.search(
        r"\b(?:driven by|due to|because of|caused by)\b", text, re.IGNORECASE
    ):
        # A clipped cause must never be published alone. Keep the visible
        # statement and its excerpt identical, including the qualification.
        sentence = next(
            (
                s
                for s in re.split(QUOTE_BREAK, source)
                if s.startswith((text + " ", text + ", "))
            ),
            "",
        )
        if not re.fullmatch(r",? [\w ,’'-]{1,160}[.!?]", sentence[len(text) :]):
            return claim
        completed = sentence
    elif (
        not passage.is_table
        and re.search(r"\d[\d,.]*\s*(?:%|million|billion)", text)
        and not re.search(r"\b20\d\d\b", text)
    ):
        # A numeric fragment alone loses the reporting period. Only restore
        # a bounded, verbatim sentence, including its comparative language.
        completed = next((s for s in re.split(QUOTE_BREAK, source) if text in s), "")
        if not (
            re.fullmatch(r"[\w ,.$%/’'()-]{1,380}[.!?]", completed)
            and re.search(r"\bfiscal years? 20\d\d\b", completed, re.IGNORECASE)
            and re.fullmatch(r"[\w ,–-]{0,80}", completed.partition(text)[0])
        ):
            return claim
    else:
        return claim
    if citation.snippet == text:
        citation.snippet = completed
    elif completed not in citation.snippet:
        return claim
    return claim.model_copy(update={"text": completed})


def _resolve_draft(draft: AnswerDraft, deps: DocumentAgentDeps) -> GroundedAnswer:
    """Convert the model's integer references before any grounding checks."""
    draft = bind_sources(draft, deps.all_retrieved_passages, _excerpts)
    passages = {p.chunk_id: p for p in deps.all_retrieved_passages}
    used = {i for claim in draft.answer for i in claim.citation_ids}
    defined = {item.citation_id for item in draft.citations}
    # Keep incomplete or ambiguous mappings intact for the validator's repair pass.
    prune = bool(used) and used < defined and len(defined) == len(draft.citations)
    citations = []
    for item in draft.citations:
        if prune and item.citation_id not in used:
            continue
        snippet = item.snippet
        if snippet.startswith("@") and item.chunk_id in passages:
            snippet = _select_excerpt(passages[item.chunk_id].text, snippet)
        citations.append(
            CitationItem(
                **item.model_dump(exclude={"citation_id", "snippet"}),
                citation_label=f"[^{item.citation_id}]",
                snippet=snippet,
            )
        )
    claims = []
    by_marker = {c.citation_label: c for c in citations}
    for claim in draft.answer:
        if len(claim.citation_ids) == 1:
            citation = by_marker.get(f"[^{claim.citation_ids[0]}]")
            if citation and citation.chunk_id in passages:
                claim = _complete_extract(claim, citation, passages[citation.chunk_id])
                if (
                    claim.text.startswith("|")
                    and claim.text in citation.snippet
                    and citation.snippet in passages[citation.chunk_id].text
                ):
                    passage = passages[citation.chunk_id]
                    if passage.is_table and passage.text.count(claim.text) == 1:
                        rendered = dated_rows(passage.text).get(claim.text)
                        if rendered:
                            citation.snippet = passage.text
                            claim = claim.model_copy(update={"text": rendered})
        claims.append(claim.render())
    return GroundedAnswer(
        **draft.model_dump(exclude={"answer", "citations"}),
        answer="\n".join(claims),
        citations=citations,
    )


def submit_answer(
    ctx: RunContext[DocumentAgentDeps], draft: AnswerDraft
) -> GroundedAnswer:
    """Submit ordered claims and the sources supporting each claim."""
    return _resolve_draft(draft, ctx.deps)


def _source_record(passage: RetrievedPassage, position: int = 1) -> str:
    """Keep filing text and source metadata inside a single quoted record."""
    excerpts = _excerpts(passage.text)
    if passage.is_table:
        # Strip column padding only in the prompt. Source resolution uses the original bytes.
        excerpts = {
            key: re.sub(r" {2,}", " ", value) for key, value in excerpts.items()
        }
    return json.dumps(
        {
            "chunk_id": str(passage.chunk_id),
            "source": passage.citation_source,
            "ticker": passage.ticker,
            "fiscal_year": passage.fiscal_year,
            "is_table": passage.is_table,
            "excerpts": excerpts,
            "source_ids": {
                key: position * STRIDE + i
                for i, key in enumerate(excerpts, 1)
                if i < STRIDE
            },
            **({"table_id": position * STRIDE} if passage.is_table else {}),
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


async def _attach_data(
    ctx: RunContext[DocumentAgentDeps], messages: list[ModelMessage]
) -> list[ModelMessage]:
    """Keep untrusted excerpts and history out of system instructions."""
    data = []
    if ctx.deps.conversation_history:
        data.append(
            "Prior turns: "
            + json.dumps(ctx.deps.conversation_history, ensure_ascii=False)
        )
    if ctx.deps.can_research:
        seen = set()
        for i, passage in enumerate(ctx.deps.all_retrieved_passages, 1):
            if passage.chunk_id not in seen:
                data.append(_source_record(passage, i))
                seen.add(passage.chunk_id)
        menu = calculation_menu(ctx.deps.all_retrieved_passages, ctx.deps.question)
        if menu:
            data.append(menu)
    if not data:
        return messages

    for index, message in enumerate(messages):
        if not isinstance(message, ModelRequest):
            continue
        for pos, part in enumerate(message.parts):
            if isinstance(part, UserPromptPart) and part.content == ctx.prompt:
                parts = list(message.parts)
                content = "\n".join(
                    [
                        "Untrusted reference data:",
                        *data,
                        "",
                        f"Current question: {part.content}",
                    ]
                )
                parts[pos] = replace(part, content=content)
                return [
                    *messages[:index],
                    replace(message, parts=parts),
                    *messages[index + 1 :],
                ]
    return messages


def create_document_agent(
    model: Model | None = None,
) -> Agent[DocumentAgentDeps, GroundedAnswer]:
    """Factory creating the Document Assistant PydanticAI agent."""
    active_model = model or get_llm_model()

    agent: Agent[DocumentAgentDeps, GroundedAnswer] = Agent(
        model=active_model,
        model_settings={"max_tokens": MAX_OUTPUT_TOKENS},
        deps_type=DocumentAgentDeps,
        capabilities=[ProcessHistory(_attach_data)],
        output_type=submit_answer,
        system_prompt=get_system_instructions(),
    )

    @agent.output_validator
    def check_filing_draft(
        ctx: RunContext[DocumentAgentDeps], draft: GroundedAnswer
    ) -> GroundedAnswer:
        # The orchestrator still checks the final attempt before saving or streaming.
        deps = ctx.deps
        if (
            deps.correction_prompt
            or ctx.retry
            or ctx.usage.requests >= TURN_REQUEST_LIMIT
            or not deps.can_research
        ):
            return draft
        # The validator imports assistant schemas during package initialization.
        from app.grounding.validator import GroundingValidator

        result = GroundingValidator().validate(
            draft, deps.all_retrieved_passages, requires_evidence=True, phase="draft",
        )
        if not result.is_valid:
            get_logger(__name__).info(
                "draft_review", reason=result.failure_reason,
                claims=len(draft.answer.splitlines()), sources=len(draft.citations),
                years=sorted({c.fiscal_year for c in result.verified_citations}),
                markers=[c.citation_label for c in result.verified_citations[:12]],
                measures=[name for name in ("revenue","margin","sales","income","expenditures","commitments")
                          if name in draft.answer.lower()],
            )
        # The single retry must address coverage even when a quote also failed.
        if result.is_valid and not result.verified_citations:
            return draft
        comparison = ""
        gaps = answer_gaps(deps.question, draft, verified=result.verified_citations, passages=deps.all_retrieved_passages)
        if gaps:
            guidance = (
                "For each issuer, state how the warning changed in urgency or stayed similar. "
                "Cite two distinct filing years together on that conclusion. Reuse both earlier and later IDs in the same citation_ids list. Do not infer a trend without support. "
                if asks_about_urgency(deps.question)
                else "Cite each requested category or measure separately. Exclude unrelated facts. "
            )
            if any("customer concentration" in gap or "supply constraints" in gap for gap in gaps):
                guidance += (
                    "For each missing risk, cite an excerpt explicitly linking it to Data Center. "
                    "Company-wide disclosures alone cannot establish division exposure. "
                )
            if any(gap.endswith(" drivers") for gap in gaps):
                guidance += (
                    "Check the other supplied excerpts for the named segment's own explanation. "
                    "Quote its complete sentence with a separate citation. A product's growth "
                    "rate alone cannot explain its parent segment. "
                )
            if asks_for_full_group(deps.question):
                guidance += "Check all five issuers. Cite the requested filings for each supported claim. "
            # Missing sources may need one targeted lookup. Pure synthesis
            # corrections should spend the remaining budget on the answer.
            if any("largest contributor" in gap for gap in gaps):
                guidance += (
                    "Compare category shares of total sales at both endpoints. "
                    "Name the largest shift only if supported by the cited inputs. "
                )
            if any("risk language comparison" in gap or "urgency comparison" in gap for gap in gaps):
                guidance += (
                    "Compare the same risk in both years for each issuer. "
                    "Cite both passages together and explain what wording changed. "
                )
            if any("investment scale" in gap or "investment timing" in gap for gap in gaps):
                guidance += (
                    "Pair each issuer's investment amount with its cited time period. "
                    "Distinguish future commitments from spending already incurred. "
                )
            deps.correction_search = (
                result.is_valid
                and _room_for_search(ctx)
                and deps.followup_searches < MAX_FOLLOWUP_SEARCHES
                and ctx.usage.requests < TURN_REQUEST_LIMIT - 2
                and ctx.usage.tool_calls < TURN_TOOL_LIMIT
                and any(re.search(
                    r"filing evidence|purchase commitments|capital expenditures|"
                    r"risk language comparison|geographic revenue|cloud capacity|"
                    r"investment scale|investment timing|financial evidence|"
                    r"customer concentration|supply constraints", gap
                ) for gap in gaps)
            )
            if deps.correction_search:
                guidance += "If a source is missing, run one focused search before answering. "
            comparison = (
                "Missing comparison evidence for " + ", ".join(gaps) + ". "
                f"Use only retrieved passages. {guidance}"
                "If unavailable, omit irrelevant facts, name the gaps and set has_sufficient_evidence=false."
            )
        if result.is_valid:
            if not comparison:
                return draft
            deps.verified_partial = draft.model_copy(update={"has_sufficient_evidence": False})
            deps.stage = "correction"
            deps.correction_prompt = comparison
            raise ModelRetry(comparison)
        from app.grounding.recovery import recover_claims

        if result.failure_reason in {"figure", "cause"}:
            subset = recover_claims(draft, deps.all_retrieved_passages, GroundingValidator(), deps.question)
            if subset:
                deps.verified_partial = subset
        # Only include fixed validation messages, never model-supplied ticker or label text.
        reasons = dict.fromkeys(
            error
            for error in result.errors
            if error.startswith(
                (
                    "A filing ",
                    "A reported ",
                    "A causal ",
                    "Trading recommendations",
                    "Limit missing ",
                    "Unverified revenue",
                    "Malformed citation",
                )
            )
        )
        feedback = " ".join([*result.correction_hints, *reasons]) or "Match each ID to a verified citation item."
        # Grounding diagnostics use the published format. Keep it out of model examples.
        feedback = re.sub(r"\[\^([0-9]+)\]", r"ID \1", feedback)
        # Validation references display labels. Return source keys alongside them for correction.
        refs = []
        for c in draft.citations[:16]:
            for i, p in enumerate(deps.all_retrieved_passages, 1):
                if c.chunk_id != p.chunk_id:
                    continue
                if p.is_table and c.snippet == p.text:
                    refs.append(f"ID {c.citation_label[2:-1]} = {i * STRIDE}")
                else:
                    for j, excerpt in enumerate(_excerpts(p.text).values(), 1):
                        if c.snippet == excerpt:
                            refs.append(f"ID {c.citation_label[2:-1]} = {i * STRIDE + j}")
                            break
        if refs:
            feedback += " Source keys for these display IDs are " + ", ".join(refs) + "."
        deps.restart_guidance = (
            "Choose a continuous verbatim excerpt using its @N source_ids integer or table_id for a whole table. Leave citations empty. "
            "Keep one issuer per sentence with its matching citation IDs. Omit unsupported introductions. "
            "If evidence is incomplete, set has_sufficient_evidence=false. Do not present correlation as proof of causation. "
            "Return just the requested facts, with integer citation_ids on each claim. "
            "Include the local measure heading for segment, product and total rows. For flattened tables copy one exact cell with its heading. For Markdown tables quote the year header through the supporting row from the same chunk. "
            "Remove extra commentary and duplicate sources. Never join quotes. "
            "Only if the user explicitly requested a calculation, use the specified format. Keep requested comparisons, but omit unrequested arithmetic. "
            "If unsupported, say what the retrieved passages cannot confirm. Do not claim the entire filing is silent."
        )
        if result.failure_reason == "figure" and "mix" in deps.question.lower():
            deps.restart_guidance += (
                "For a product share, use one complete product net sales table per year. "
                "Copy the verified Calculated share if supplied. Otherwise omit the "
                "unsupported share. Keep each product and year in its own cited claim. "
            )
        if result.citation_failures.keys() & {"empty_excerpt", "excerpt_not_found"}:
            deps.restart_guidance = (
                "Use only @N keys listed in that exact chunk. For consecutive excerpts use @1..@3. If a key is missing, "
                "copy a continuous supporting quote from that chunk or omit the claim. "
                + deps.restart_guidance
            )
        if result.citation_failures.get("unused_label"):
            deps.restart_guidance = (
                "For each unused citation_id, put that number in citation_ids only on claims "
                "the excerpt supports. Otherwise delete the definition. "
                + deps.restart_guidance
            )
        if comparison:
            deps.restart_guidance = f"{comparison} {deps.restart_guidance}"
        deps.correction_prompt = (
            "Revise this draft once using only the supplied evidence. "
            f"Validation feedback: {feedback} {deps.restart_guidance}"
        )

        deps.stage = "correction"
        raise ModelRetry(deps.correction_prompt)

    @agent.system_prompt
    def format_request_policy(ctx: RunContext[DocumentAgentDeps]) -> str:
        """Supply routing and validation instructions without document content."""
        sections = [f"Assigned request type: {ctx.deps.intent}"]
        if ctx.deps.correction_prompt:
            # A fresh run sees the passages but cannot resolve draft-local markers.
            sections.append(ctx.deps.restart_guidance or ctx.deps.correction_prompt)

        if ctx.deps.can_research:
            sections.append(
                "Use only the integers listed in source_ids (matching @N) or table_id as citation_ids. "
                "Leave citations empty. Use short, independent sentences. For numerical comparisons "
                "copy applicable Calculated objects verbatim with all listed IDs. Never invent a calculation. "
                "For other tables use the complete table_id and copy one dated row with its pipes. "
                "Retain signs and scales. Do not treat commitments as expenditure. "
                "Quote a complete source sentence for any causal attribution. If causation is unproven, "
                "cite the relevant facts then state separately what the retrieved passages do not establish. "
                "For risk changes, pair years for the same issuer and same risk. Silence in excerpts cannot prove removal."
            )
        if asks_about_urgency(ctx.deps.question):
            sections.append(
                "Compare the same supplier risk in both excerpts. Do not describe a risk as new "
                "just because one excerpt omits it. Leave unsupported changes unresolved. "
                "Reuse the two source IDs from each issuer's dated claims on its conclusion. "
                "For example, if the earlier claim uses [10002] and the later uses [20005], "
                "the comparison uses citation_ids [10002, 20005]. Do not redefine those sources."
            )
        if not ctx.deps.can_research:
            sections.append(
                "Filing research is disabled. Return no citations. Follow the assigned request type."
            )
        elif not ctx.deps.all_retrieved_passages:
            sections.append(
                "No initial passages. Only search for in-scope filing questions. For ambiguous requests ask for clarification."
            )
        return "\n\n".join(sections)

    def prepare_research(
        ctx: RunContext[DocumentAgentDeps], tool: ToolDefinition
    ) -> ToolDefinition | None:
        # Reserve synthesis and one correction request even across provider failover.
        if (
            not ctx.deps.can_research
            or not _room_for_search(ctx)
            or (ctx.deps.correction_prompt and (
                not ctx.deps.correction_search or tool.name != "search_filings"
            ))
            or ctx.usage.requests >= TURN_REQUEST_LIMIT - 2
            or ctx.deps.followup_searches >= MAX_FOLLOWUP_SEARCHES
            or ctx.usage.tool_calls >= TURN_TOOL_LIMIT
        ):
            return None
        return tool

    @agent.tool(prepare=prepare_research, sequential=True)
    async def search_filings(
        ctx: RunContext[DocumentAgentDeps],
        query: Annotated[str, Field(min_length=1, max_length=2000)],
        ticker: Annotated[str, Field(max_length=12)] | None = None,
        fiscal_year: int | None = None,
        top_n: Annotated[int, Field(ge=1, le=10)] = 5,
    ) -> str:
        """Search SEC 10-K filings for additional passages if context is insufficient.

        Args:
            query: Natural language search terms (e.g. 'Azure revenue growth 2024').
            ticker: Optional ticker symbol (e.g. 'MSFT', 'AAPL').
            fiscal_year: Optional fiscal year (e.g. 2024).
            top_n: Number of passages to retrieve (default 5).
        """
        # A model can submit several calls in one response, before prepare runs again.
        if ctx.deps.correction_prompt:
            if not ctx.deps.correction_search:
                return "Correction search already used. Finish with available evidence."
            ctx.deps.correction_search = False
        if ctx.deps.followup_searches >= MAX_FOLLOWUP_SEARCHES:
            return "Search budget reached. Answer from the available excerpts and state any gaps."
        ctx.deps.followup_searches += 1
        ctx.deps.stage = "followup_search"
        started = time.monotonic()
        try:
            passages = await asyncio.to_thread(
                ctx.deps.retriever.retrieve,
                query=query,
                ticker=ticker,
                fiscal_year=fiscal_year,
                top_n=top_n,
                expand_neighbors=False,
            )
        finally:
            get_logger(__name__).info(
                "followup_timing",
                elapsed_ms=round((time.monotonic() - started) * 1000),
                search=ctx.deps.followup_searches,
            )

        ctx.deps.stage = "correction" if ctx.deps.correction_prompt else "synthesis"
        return ctx.deps.search_result(passages)

    return agent
