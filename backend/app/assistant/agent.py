"""PydanticAI agent definition for Document Assistant."""

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Annotated

from pydantic import Field
from pydantic_ai import Agent, ModelRetry, RunContext
from pydantic_ai.models import Model
from pydantic_ai.tools import ToolDefinition

from app.assistant.instructions import get_system_instructions
from app.assistant.model import get_llm_model
from app.assistant.schemas import GroundedAnswer
from app.retrieval.models import RetrievedPassage
from app.retrieval.retriever import Retriever

TURN_REQUEST_LIMIT = 8
TURN_TOOL_LIMIT = 6
MAX_FOLLOWUP_SEARCHES = 2


@dataclass
class DocumentAgentDeps:
    """Dependencies injected into the Document Assistant agent per run."""

    retriever: Retriever
    initial_passages: list[RetrievedPassage] = field(default_factory=list)
    all_retrieved_passages: list[RetrievedPassage] = field(default_factory=list)
    conversation_history: str = ""
    correction_prompt: str = ""
    followup_searches: int = 0

    def __post_init__(self) -> None:
        if self.initial_passages and not self.all_retrieved_passages:
            self.all_retrieved_passages = list(self.initial_passages)

    def register_passages(self, passages: Sequence[RetrievedPassage]) -> None:
        """Register newly retrieved passages into the dependency tracking store."""
        existing_ids = {p.chunk_id for p in self.all_retrieved_passages}
        for p in passages:
            if p.chunk_id not in existing_ids:
                self.all_retrieved_passages.append(p)
                existing_ids.add(p.chunk_id)


def create_document_agent(
    model: Model | None = None,
) -> Agent[DocumentAgentDeps, GroundedAnswer]:
    """Factory creating the Document Assistant PydanticAI agent."""
    active_model = model or get_llm_model()

    agent: Agent[DocumentAgentDeps, GroundedAnswer] = Agent(
        model=active_model,
        deps_type=DocumentAgentDeps,
        output_type=GroundedAnswer,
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
            or not deps.all_retrieved_passages
        ):
            return draft
        # The validator imports assistant schemas during package initialization.
        from app.grounding.validator import GroundingValidator

        result = GroundingValidator().validate(
            draft, deps.all_retrieved_passages, requires_evidence=True
        )
        if result.is_valid:
            return draft
        # Only include fixed validation messages, never model-supplied ticker or label text.
        reasons = dict.fromkeys(
            error
            for error in result.errors
            if error.startswith(
                (
                    "A filing ",
                    "A reported ",
                    "Limit missing ",
                    "Unverified revenue",
                    "Malformed citation",
                )
            )
        )
        feedback = " ".join(reasons) or "Match each marker to a verified citation item."
        deps.correction_prompt = (
            "Revise this draft once using only the supplied evidence. "
            f"Validation feedback: {feedback} "
            "Copy a short, continuous verbatim excerpt from the cited chunk. "
            "Keep one issuer per sentence with its matching marker. Omit unsupported introductions. "
            "If evidence is incomplete, set has_sufficient_evidence=false. Do not present correlation as proof of causation. "
            "Return just the requested facts, with one marker per sentence. "
            "Use one exact cell per citation, with its own chunk ID. "
            "Remove extra commentary and duplicate sources. Never join quotes. "
            "Only if the user explicitly requested a calculation, use the specified format. Otherwise omit comparisons and arithmetic. "
            "If unsupported, say what the retrieved passages cannot confirm. Do not claim the entire filing is silent."
        )

        raise ModelRetry(deps.correction_prompt)

    @agent.system_prompt
    def format_retrieved_context(ctx: RunContext[DocumentAgentDeps]) -> str:
        """Inject conversation history and retrieved source passages into the prompt context."""
        sections = []
        if ctx.deps.correction_prompt:
            # A replacement model starts without the previous retry message.
            sections.append(ctx.deps.correction_prompt)

        if ctx.deps.conversation_history:
            sections.append(
                "--- PRIOR CONVERSATION HISTORY (RECENT TURNS IN THIS THREAD) ---\n"
                f"{ctx.deps.conversation_history}\n"
                "--- END CONVERSATION HISTORY ---\n"
                "Use prior turns to resolve follow-up questions, pronouns ('they', 'that', 'those margins'), and comparisons. "
                "Always cite new source passages from below for newly introduced facts."
            )

        if not ctx.deps.all_retrieved_passages:
            sections.append(
                "No initial passages. Only search for in-scope filing questions. For ambiguous requests ask for clarification."
            )
        else:
            lines = [
                "--- RETRIEVED SOURCE PASSAGES IN CONTEXT ---",
                "Use these source passages to construct your answer. Only the text below each Chunk ID can be quoted for that ID.",
            ]
            for i, p in enumerate(ctx.deps.all_retrieved_passages, start=1):
                table_badge = " [FINANCIAL TABLE]" if p.is_table else ""
                lines.append(
                    f"\n[Passage [^{i}] | Chunk ID: {p.chunk_id} | {p.citation_source}{table_badge}]\n"
                    f"{p.text}"
                )
            lines.append("\n--- END OF PASSAGES ---")
            sections.append("\n".join(lines))

        return "\n\n".join(sections)

    def prepare_research(
        ctx: RunContext[DocumentAgentDeps], tool: ToolDefinition
    ) -> ToolDefinition | None:
        # Reserve synthesis and one correction request even across provider failover.
        if (
            ctx.deps.correction_prompt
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
        if ctx.deps.followup_searches >= MAX_FOLLOWUP_SEARCHES:
            return "Search budget reached. Answer from the available excerpts and state any gaps."
        ctx.deps.followup_searches += 1
        passages = await asyncio.to_thread(
            ctx.deps.retriever.retrieve,
            query=query,
            ticker=ticker,
            fiscal_year=fiscal_year,
            top_n=top_n,
            expand_neighbors=True,
        )

        ctx.deps.register_passages(passages)

        if not passages:
            return f"No matching passages found for query '{query}' (ticker={ticker}, fy={fiscal_year})."

        results = []
        for i, p in enumerate(passages, start=1):
            results.append(
                f"[Tool Result {i} | Chunk ID: {p.chunk_id} | {p.citation_source}]\n{p.text}"
            )
        return "\n\n---\n\n".join(results)

    @agent.tool(prepare=prepare_research)
    async def read_chunk(
        ctx: RunContext[DocumentAgentDeps],
        chunk_id: Annotated[str, Field(max_length=36)],
    ) -> str:
        """Retrieve full text and details for a specific chunk ID."""
        try:
            target_uuid = uuid.UUID(chunk_id)
        except ValueError:
            return f"Invalid chunk ID format: {chunk_id}"

        for p in ctx.deps.all_retrieved_passages:
            if p.chunk_id == target_uuid:
                return f"[{p.citation_source}]\n{p.text}"

        return f"Chunk ID {chunk_id} not found in retrieved session context."

    return agent
