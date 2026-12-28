"""Turn orchestrator coordinating retrieval, agent generation, validation, and persistence."""

import asyncio
import json
import re
import time
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any

from httpx import NetworkError, RemoteProtocolError, TimeoutException, TransportError
from pydantic_ai import Agent
from pydantic_ai.exceptions import (
    AgentRunError,
    ContentFilterError,
    ModelHTTPError,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
)
from pydantic_ai.usage import RunUsage, UsageLimits
from supabase import Client

from app.assistant.agent import (
    TURN_REQUEST_LIMIT,
    TURN_TOOL_LIMIT,
    DocumentAgentDeps,
    create_document_agent,
)
from app.assistant.coverage import answer_gaps, asks_about_urgency, supported_trends
from app.assistant.model import (
    FALLBACK_MODELS,
    MODEL_ALIASES,
    MODEL_DISPLAY_NAMES,
    ModelConfigurationError,
    get_llm_model,
)
from app.assistant.schemas import GroundedAnswer
from app.chat.streaming import (
    format_ai_sdk_finish_part,
    format_ai_sdk_status_part,
    format_ai_sdk_text_part,
)
from app.config import get_gemini_api_keys, settings
from app.database.chats import list_messages
from app.database.turns import TurnWrite, save_turn
from app.gemini_retry import retry_delay
from app.grounding.validator import GroundingValidator, ValidationResult
from app.issuers import covered_tickers
from app.logging import get_logger
from app.periods import change_period, fiscal_filter, has_period, year_only
from app.retrieval.comparison import comparison_scope
from app.retrieval.fusion import DEFAULT_RRF_K
from app.retrieval.models import RetrievedPassage
from app.retrieval.retriever import Retriever

logger = get_logger(__name__)


@dataclass
class TurnResult:
    """Complete result of an orchestrated conversation turn."""

    user_message_id: uuid.UUID
    assistant_message_id: uuid.UUID
    answer: GroundedAnswer
    validation: ValidationResult
    citations_saved: list[dict[str, Any]]
    passages_used: list[RetrievedPassage]


def _publishable_answer(answer: GroundedAnswer, result: ValidationResult) -> GroundedAnswer:
    if result.is_valid:
        return answer.model_copy(update={"citations": result.verified_citations})
    return GroundedAnswer(
        answer=result.sanitized_answer,
        has_sufficient_evidence=False,
        refusal_reason="Citation verification failed",
    )


def _citation_rows(
    answer: GroundedAnswer, passages: dict[uuid.UUID, RetrievedPassage]
) -> list[dict[str, Any]]:
    rows = []
    for citation in answer.citations:
        passage = passages[citation.chunk_id]
        rows.append(
            {
                "chunk_id": citation.chunk_id,
                "citation_index": int(citation.citation_label[2:-1]),
                "ticker": passage.ticker,
                "filing_type": passage.filing_type,
                "filing_date": passage.filing_date,
                "section": citation.section or None,
                "page": passage.page,
                "snippet": citation.snippet.strip(),
            }
        )
    return rows


def _year_followup(
    prompt: str, history: list[dict[str, Any]], ticker: str | None
) -> str | None:
    """Carry the prior question's metrics into a year-only follow-up."""
    year = fiscal_filter(prompt)
    if not ticker or not year or not year_only(prompt):
        return None
    issuer, turns = _active_topic(history)
    if issuer != ticker:
        return None
    for turn in reversed(turns):
        if turn["role"] == "user" and not year_only(turn["content"]):
            return change_period(turn["content"], year)
    return None


def _extract_ticker_and_fy(query: str) -> tuple[str | None, int | None]:
    tickers = covered_tickers(query)
    ticker = tickers.pop() if len(tickers) == 1 else None
    fiscal_year = fiscal_filter(query)
    return ticker, fiscal_year


UNINDEXED_COMPANIES = {
    "tesla", "tsla", "netflix", "nflx", "meta", "facebook", "uber",
    "disney", "berkshire", "intel", "intc", "amd", "jpmorgan", "jpm",
    "goldman", "goldman sachs", "boeing", "exxon", "walmart", "target",
    "general electric", "ford", "gm", "general motors", "pfizer", "moderna",
}

TRADING_ADVICE_TRIGGERS = [
    r"\b(?:should|would)\s+(?:i|we)\s+(buy|sell|invest|short|hold|trade)\b",
    r"\b(buy|sell|hold)\s+rating\b",
    r"\bprice\s+target\b",
    r"\bstock\s+recommendations?\b",
    r"\b(?:recommend|advise)\s+(?:me to )?(?:buying|selling|holding|investing in)\b",
    r"\bis\s+[a-z0-9]+\s+a\s+(good\s+)?(buy|sell|investment)\b",
    r"\bwhich\s+stock\s+should\s+i\b",
]

ANALYST_UTILITY_TRIGGERS = [
    r"\b=(xirr|xnpv|irr|npv|index|match|sumifs|vlookup)\b",
    r"\b(xirr|xnpv|irr|npv)\s+(formula|in\s+excel|in\s+google\s+sheets)\b",
    r"\b(in|formula\s+in)\s+(excel|spreadsheet|sheets)\b",
    r"\b(cagr|wacc)\s+formula\b",
    r"\b(how\s+do\s+i\s+calculate|formula\s+for|how\s+to\s+calculate)\s+[a-z0-9\s()=]+\s+in\s+excel\b",
    r"\b(is\s+it\s+[a-z]+\s+or\s+[a-z]+|spelling\s+of|how\s+to\s+spell|is\s+it\s+spelled|how\s+is\s+[a-z]+\s+spelled)\b",
    r"\b(renaissance|rennaissance)\b",
    r"\b(convert\s+\d+\s+bps|basis\s+points\s+to\s+percent)\b",
]

FINANCIAL_HISTORY_AND_MACRO_TRIGGERS = [
    # Crises & market panics
    r"\b(2008|subprime)\s+(financial\s+crisis|mortgage\s+crisis|crisis|collapse)\b",
    r"\bfinancial\s+crisis\s+of\s+2008\b",
    r"\b(1987|black\s+monday)\s+(market\s+)?(crash|panic)\b",
    r"\b(1929|great)\s+(market\s+)?(crash|depression)\b",
    r"\bdot[- ]?com\s+(bubble|crash)\b",
    r"\b(tulip\s+mania|south\s+sea\s+bubble|panic\s+of\s+1907)\b",
    r"\b(ltcm|long[- ]term\s+capital\s+management)\b",
    r"\b(lehman\s+brothers|bear\s+stearns)\s+(collapse|bankruptcy|crisis)\b",
    r"\b(subprime\s+mortgage|cdo|cds|credit\s+default\s+swap|mortgage[- ]backed\s+securit)\w*\b",
    r"\b(tarp|troubled\s+asset\s+relief\s+program|bailout|bank\s+bailout)\b",
    # Scandals & forensic accounting
    r"\b(enron|worldcom|tyco|healthsouth|wirecard)\b",
    r"\b(madoff|ponzi\s+scheme)\b",
    r"\b(repo\s+105|accounting\s+scandal|accounting\s+fraud|financial\s+fraud)\b",
    r"\b(special\s+purpose\s+entit\w*|spe\b|mark[- ]to[- ]market\s+accounting)\b",
    # Regulation & central banking
    r"\b(dodd[- ]frank|sarbanes[- ]oxley|sox\b|glass[- ]steagall|volcker\s+rule|basel\s+(i{1,3}|accords?))\b",
    r"\b(federal\s+reserve|monetary\s+policy|quantitative\s+easing|quantitative\s+tightening|interest\s+rate\s+hike)\b",
    r"\b(yield\s+curve\s+inversion|inverted\s+yield\s+curve|liquidity\s+crisis|credit\s+crunch)\b",
    r"\b(capital\s+budgeting|wacc\b|discounted\s+cash\s+flow|dcf\b|capm\b|asc\s+(606|842|350)|goodwill\s+impairment)\b",
]

ELLIPTICAL_FOLLOWUP_INDICATORS = [
    r"\b(they|their|them|that|those|it|its|this)\b",
    r"\b(compare|compared|comparing|comparison|versus|vs\.?)\b",
    r"\b(operating\s+margin|operating\s+income|net\s+income|revenue|sales|capex|cash\s+flow|segment)\b",
    r"\b(202[0-5]|fy2[0-5]|prior\s+year|previous\s+year)\b",
    r"^(and|what\s+about|how\s+about|why\s+did|did\s+they|break\s+down)\b",
]

FILING_METRIC_TERMS = [
    r"\bservices\s+revenue\b",
    r"\bnet\s+sales\b",
    r"\bsegment\s+(operating\s+income|revenue|sales|results)\b",
    r"\boperating\s+income\b",
    r"\bnet\s+income\b",
    r"\bcloud\s+revenue\b",
    r"\bcash\s+payments\s+for\s+property\b",
    r"\bpurchases\s+of\s+property\b",
    r"\bcapital\s+expenditures\b",
    r"\bcapex\b",
    r"\bshare\s+repurchases\b",
    r"\bcash\s+dividends\b",
    r"\bremaining\s+performance\s+obligations\b",
    r"\brpo\b",
    r"\bcustomer\s+concentration\b",
    r"\bresearch\s+and\s+development\s+expense\b",
    r"\br&d\s+expense\b",
    r"\b10[- ]?k\b",
    r"\bannual\s+report\b",
    r"\bsec\s+filings?\b",
    r"\brisk[- ]factor\s+language\b",
    r"\bfilings\s+(?:prove|show|establish|disclose|report)\b",
]

GENERAL_FINANCE_KEYWORDS = [
    "inflation", "deflation", "stagflation", "cpi", "recession",
    "interest rate", "gdp", "central bank", "liquidity", "valuation",
    "equity", "debt", "bond", "treasury", "wacc", "ebitda", "capital budgeting",
    "amortization", "depreciation", "operating margin", "gross margin",
    "financial crisis", "market crash", "ponzi scheme", "forensic accounting",
]


_DEFINITION = re.compile(
    r"(?:define|what is|explain) (?:the )?(operating margin|gross margin|net income|"
    r"revenue|net sales|capex|capital expenditures|operating income)"
    r"(?: in (?:one sentence|simple terms|plain english))?[?.]?",
    re.IGNORECASE,
)


def _followup_signal(text: str) -> bool:
    if any(re.search(pat, text) for pat in FINANCIAL_HISTORY_AND_MACRO_TRIGGERS):
        return False
    if re.match(r"^(?:what is|define|explain) ", text) and any(
        term in text for term in GENERAL_FINANCE_KEYWORDS
    ) and not re.search(r"\b(its|their)\b", text):
        return False
    if re.search(r"\b(inflation|deflation|gdp|recession|interest rates?)\b", text):
        return False
    return has_period(text) or any(re.search(p, text) for p in ELLIPTICAL_FOLLOWUP_INDICATORS)


def _active_topic(history: list[dict[str, Any]]) -> tuple[str | None, list[dict[str, Any]]]:
    """Only user questions establish an issuer. Stop at a new topic or comparison."""
    for index in reversed(range(len(history))):
        if history[index]["role"] != "user":
            continue
        question = history[index]["content"]
        intent = _classify_query_intent(question, [])
        tickers = covered_tickers(question)
        if tickers:
            if len(tickers) == 1 and intent == "sec_filing_rag":
                return tickers.pop(), history[index:]
            break
        if intent not in {"sec_filing_rag", "out_of_domain_refusal", "general_finance"}:
            break
        if not _followup_signal(question.lower()) or _DEFINITION.fullmatch(question.strip()):
            break
    return None, []


def _classify_query_intent(
    user_content: str,
    prior_messages: list[dict[str, Any]],
) -> str:
    """Determine routing path for incoming query across Meridian's 6-Gate Architecture.
    
    Returns one of:
      - 'trading_advice_refusal'
      - 'unindexed_issuer_refusal'
      - 'sec_filing_rag'
      - 'sec_filing_rag_inherited'
      - 'greeting_lifecycle'
      - 'analyst_utility'
      - 'general_finance'
      - 'out_of_domain_refusal'
    """
    lower_query = user_content.lower().strip()
    detected_tickers = covered_tickers(user_content)

    if re.fullmatch(
        r"(?:what is|define|explain) (?:a |the )?(?:price target|(?:buy|sell|hold) rating)[?.]?",
        lower_query,
    ):
        return "general_finance"

    # 1. Trading advice refusal check
    for pat in TRADING_ADVICE_TRIGGERS:
        if re.search(pat, lower_query):
            return "trading_advice_refusal"

    # 2. Unindexed company check (only when no covered tickers are mentioned)
    if not detected_tickers:
        for comp in UNINDEXED_COMPANIES:
            if re.search(rf"\b{comp}\b", lower_query):
                return "unindexed_issuer_refusal"

    # 3. Explicit covered ticker(s) or cross-company comparison (including mixed queries)
    if len(detected_tickers) >= 1:
        return "sec_filing_rag"

    # 4. Analyst utilities & greetings (when no covered ticker explicitly mentioned)
    if _is_low_information_greeting(user_content):
        return "greeting_lifecycle"

    for pat in ANALYST_UTILITY_TRIGGERS:
        if re.search(pat, lower_query):
            return "analyst_utility"

    # 5. Check if it's a general finance, financial history, crisis, or regulatory query
    is_gen_finance = any(re.search(pat, lower_query) for pat in FINANCIAL_HISTORY_AND_MACRO_TRIGGERS)

    # A standalone definition does not inherit the prior company or its evidence policy.
    if _DEFINITION.fullmatch(lower_query):
        return "general_finance"

    if prior_messages and _followup_signal(lower_query) and _active_topic(prior_messages)[0]:
        return "sec_filing_rag_inherited"

    if is_gen_finance:
        return "general_finance"

    # 7. Check for filing metric cues without ticker (e.g. "Services revenue?", "10-K filings")
    if any(re.search(pat, lower_query) for pat in FILING_METRIC_TERMS):
        return "sec_filing_rag"

    # 8. Check for general finance terms/questions without filing context
    if any(ft in lower_query for ft in GENERAL_FINANCE_KEYWORDS):
        return "general_finance"

    return "out_of_domain_refusal"



@dataclass(frozen=True)
class _LocalAnswer:
    output: GroundedAnswer


_POLICY = "Meridian Research policy"


MODEL_DEADLINE = 75.0
# Reserve 35 seconds for a replacement within the original turn budget.
PRIMARY_DEADLINE = 40.0
TURN_TOKEN_LIMIT = 100_000


async def _run_agent_with_failover(
    agent: Agent[DocumentAgentDeps, GroundedAnswer],
    user_content: str,
    deps: DocumentAgentDeps,
    requested_model_name: str | None = None,
) -> tuple[Any, str]:
    """Handle local responses before spending the shared model budget."""
    if deps.intent == "clarification":
        return _LocalAnswer(GroundedAnswer(
            answer="Which company, business segment and reporting period should I use?",
            has_sufficient_evidence=False,
        )), _POLICY
    if deps.intent == "trading_advice_refusal":
        refusal = GroundedAnswer(
            answer=(
                "As Meridian Research's Document Assistant, I cannot provide trading "
                "recommendations, buy/sell ratings, or price targets. I can help compare "
                "historical disclosures from covered companies' 10-K filings."
            ),
            has_sufficient_evidence=False,
            refusal_reason="Trading advice",
        )
        return _LocalAnswer(refusal), _POLICY

    raw_model_attr = getattr(agent, "model", None)
    model_name_attr = getattr(raw_model_attr, "model_name", None) if raw_model_attr else None
    if isinstance(model_name_attr, str):
        primary_model_name = model_name_attr
    elif isinstance(requested_model_name, str):
        primary_model_name = requested_model_name
    else:
        primary_model_name = settings.llm_model
    target_primary_model = str(MODEL_ALIASES.get(primary_model_name, primary_model_name))

    deps.question = user_content
    usage = RunUsage()
    limits = UsageLimits(
        request_limit=TURN_REQUEST_LIMIT,
        tool_calls_limit=TURN_TOOL_LIMIT,
        total_tokens_limit=TURN_TOKEN_LIMIT,
    )
    model = target_primary_model
    deps.verified_partial = None
    deps.stage = "generation"
    started = time.monotonic()
    try:
        async with asyncio.timeout(MODEL_DEADLINE):
            return await _attempt_models(agent, user_content, deps, model, usage, limits)
    except ContentFilterError:
        raise
    except (TimeoutError, TransportError, UsageLimitExceeded, ModelHTTPError, UnexpectedModelBehavior) as exc:
        logger.warning(
            "agent_interrupted", stage=deps.stage, reason=type(exc).__name__,
            requests=usage.requests, verified_partial=isinstance(deps.verified_partial, GroundedAnswer),
        )
        if isinstance(exc, ModelHTTPError) and not (
            exc.status_code == 429 or 500 <= exc.status_code < 600
        ):
            raise
        if isinstance(exc, (TimeoutError, TimeoutException)):
            logger.warning("agent_timeout", stage=deps.stage, requests=usage.requests)
        # A correction must not discard a grounded first draft. Publication
        # still performs its independent validation before saving any text.
        if isinstance(deps.verified_partial, GroundedAnswer):
            logger.warning("recovering_verified_partial", stage=deps.stage, reason=type(exc).__name__)
            return _LocalAnswer(deps.verified_partial), deps.attempt_model
        raise
    finally:
        elapsed = time.monotonic() - started
        logger.info(
            "agent_timing", elapsed_ms=round(elapsed * 1000),
            remaining_ms=max(0, round((MODEL_DEADLINE - elapsed) * 1000)),
            stage=deps.stage, requests=usage.requests, tools=usage.tool_calls,
            input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
        )


async def _attempt_models(
    agent: Agent[DocumentAgentDeps, GroundedAnswer], user_content: str,
    deps: DocumentAgentDeps, model: str, usage: RunUsage, limits: UsageLimits,
) -> tuple[Any, str]:
    deadline = asyncio.get_running_loop().time() + MODEL_DEADLINE
    for attempt in range(2):
        deps.attempt_model = model
        if attempt:
            deps.stage = "correction" if deps.correction_prompt else "generation"
        alternative = next((m for m in FALLBACK_MODELS if m != model), None)
        primary = asyncio.timeout(PRIMARY_DEADLINE if not attempt and alternative else None)
        started = time.monotonic()
        try:
            async with primary:
                try:
                    result = await agent.run(user_content, deps=deps, usage=usage, usage_limits=limits)
                finally:
                    logger.info(
                        "model_attempt_timing", attempt=attempt + 1, model=model,
                        remaining_ms=max(0, round((deadline - asyncio.get_running_loop().time()) * 1000)),
                        elapsed_ms=round((time.monotonic() - started) * 1000),
                        stage=deps.stage, requests=usage.requests,
                    )
            reported = getattr(getattr(result, "response", None), "model_name", None)
            if isinstance(reported, str) and reported.startswith("gemini-"):
                model = reported
            return result, model
        except (TimeoutError, TimeoutException, NetworkError, RemoteProtocolError, ModelHTTPError) as exc:
            if isinstance(exc, TimeoutError) and not primary.expired():
                raise
            # A failed retrieval tool is not evidence of a failed generation endpoint.
            if deps.stage == "followup_search":
                raise
            usage.requests += 1
            status = exc.status_code if isinstance(exc, ModelHTTPError) else None
            decision = "switch_model"
            delay = 0.0
            if isinstance(deps.verified_partial, GroundedAnswer):
                decision = "stop_with_draft"
            elif attempt or usage.requests >= TURN_REQUEST_LIMIT:
                decision = "attempt_or_request_limit"
            elif isinstance(exc, ModelHTTPError):
                if status not in {404, 429, 500, 502, 503, 504}:
                    decision = "non_retryable"
                else:
                    default = None if status == 429 else (0 if status == 404 else 1)
                    wait = retry_delay(exc.headers, exc.body, default=default)
                    if wait is None:
                        decision = "cooldown_unavailable"
                    else:
                        delay = wait
                        if status == 429:
                            decision = "retry_same"
            if decision == "switch_model" and not alternative:
                decision = "no_alternative"
            remaining = deadline - asyncio.get_running_loop().time()
            if decision in {"retry_same", "switch_model"} and delay >= remaining:
                decision = "deadline"
            logger.warning(
                "model_recovery_decision", attempt=attempt + 1, stage=deps.stage,
                model=model, status=status, reason=type(exc).__name__, action=decision,
                delay_s=delay, remaining_ms=max(0, round(remaining * 1000)),
                requests=usage.requests, limit=TURN_REQUEST_LIMIT,
            )
            if decision not in {"switch_model", "retry_same"}:
                raise
            if delay:
                await asyncio.sleep(delay)
            if decision == "retry_same":
                continue
        keys = get_gemini_api_keys()
        assert alternative is not None
        model = alternative
        agent = create_document_agent(
            model=get_llm_model(model, api_key=keys[-1] if keys else None)
        )
    raise AssertionError("Unreachable model attempt")


async def _execute_retrieval(
    retriever: Any,
    query: str,
    ticker: str | None,
    fiscal_year: int | None,
    top_n: int | None = None,
    expand_neighbors: bool = False,
) -> list[Any]:
    """Execute retrieval asynchronously if supported to keep event loop free, with sync fallback for test mocks."""
    if top_n is None:
        scope = comparison_scope(query, ticker, fiscal_year)
        top_n = scope.passage_limit if scope else 5
    if hasattr(retriever, "retrieve_async"):
        res = retriever.retrieve_async(
            query=query,
            ticker=ticker,
            fiscal_year=fiscal_year,
            top_n=top_n,
            expand_neighbors=expand_neighbors,
        )
        if asyncio.iscoroutine(res) or hasattr(res, "__await__"):
            return await res
        if isinstance(res, list):
            return res
    return await asyncio.to_thread(
        retriever.retrieve,
        query=query,
        ticker=ticker,
        fiscal_year=fiscal_year,
        top_n=top_n,
        expand_neighbors=expand_neighbors,
    )

def _recent_turns(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep prompt order and the newest saved answer per prompt."""
    turns = {}
    current = None
    for index, row in enumerate(rows):
        if row["role"] == "user":
            current = str(row.get("id", index))
            turns[current] = [row]
        elif row["role"] == "assistant":
            parent = (row.get("ai_sdk_metadata") or {}).get("parent_user_message_id", current)
            if isinstance(parent, str) and parent in turns:
                turns[parent][1:] = [row]
    return [row for turn in turns.values() for row in turn if row.get("content")][-6:]


@dataclass(frozen=True)
class ChatRetrieval:
    intent: str
    query: str
    ticker: str | None = None
    fiscal_year: int | None = None
    followup: str | None = None

    @property
    def is_filing(self) -> bool:
        return self.intent.startswith("sec_filing_rag")

    async def retrieve(self, retriever: Retriever) -> list[RetrievedPassage]:
        if not self.is_filing:
            return []
        logger.info("retrieving_filings")
        started = time.monotonic()
        try:
            return await _execute_retrieval(retriever, self.query, self.ticker, self.fiscal_year)
        finally:
            logger.info("retrieval_timing", elapsed_ms=round((time.monotonic() - started) * 1000))


def plan_retrieval(user_content: str, prior_messages: list[dict[str, Any]]) -> ChatRetrieval:
    """Use the same intent and history rules for both chat paths and evaluation."""
    intent = _classify_query_intent(user_content, prior_messages)
    # Resolve references before a broad search can pick an arbitrary company.
    if intent not in {"trading_advice_refusal", "unindexed_issuer_refusal"} and re.search(
        r"\b(?:this|that|its|their)\s+(?:business\s+|operating\s+)?(?:segment|division|unit)\b",
        user_content, re.IGNORECASE,
    ):
        active, _ = _active_topic(prior_messages)
        named = covered_tickers(user_content)
        if not active or (named and named != {active}):
            return ChatRetrieval("clarification", user_content)
        if not named:
            intent = "sec_filing_rag_inherited"

    if not intent.startswith("sec_filing_rag"):
        return ChatRetrieval(intent, user_content)

    ticker, fiscal_year = _extract_ticker_and_fy(user_content)
    if intent != "sec_filing_rag_inherited":
        return ChatRetrieval(intent, user_content, ticker, fiscal_year)

    ticker, turns = _active_topic(prior_messages)
    if not has_period(user_content) and not re.search(
        r"\b(previous|prior|last|latest|compare|trend|over time)\b", user_content, re.IGNORECASE
    ):
        for turn in reversed(turns):
            if turn["role"] == "user" and has_period(turn["content"]):
                fiscal_year = fiscal_filter(turn["content"])
                break
    followup = _year_followup(user_content, prior_messages, ticker)
    query = followup or user_content
    if not followup and ticker and ticker not in user_content.upper():
        query = f"{user_content} ({ticker})"
    return ChatRetrieval(intent, query, ticker, fiscal_year, followup)


def _conversation_history(route: ChatRetrieval, history: list[dict[str, Any]]) -> str:
    if route.intent == "general_finance":
        # Preserve adjacent finance discussion without bringing back filing answers.
        start = len(history)
        for index in reversed(range(len(history))):
            turn = history[index]
            if turn["role"] == "user":
                if _classify_query_intent(turn["content"], []) != "general_finance":
                    break
                start = index
        turns = history[start:]
    else:
        ticker, turns = _active_topic(history)
        if not route.ticker or ticker != route.ticker:
            return ""
    lines = []
    for turn in turns:
        content = turn["content"].strip()
        if turn["role"] == "assistant":
            if covered_tickers(content) - {route.ticker}:
                continue
            if len(content) > 350:
                content = content[:350] + "..."
        lines.append(f"[{turn['role'].title()}]: {content}")
    return "\n".join(lines)


def _prepare_answer(
    grounded_answer: GroundedAnswer,
    validator: GroundingValidator,
    deps: DocumentAgentDeps,
    is_filing_query: bool,
    actual_model_used: str,
    model_name: str | None,
) -> tuple[GroundedAnswer, ValidationResult, dict[str, Any]]:
    """Apply the same publication gate and metadata policy to both delivery paths."""
    val_result: ValidationResult = validator.validate(
        answer=grounded_answer,
        retrieved_passages=deps.all_retrieved_passages,
        requires_evidence=is_filing_query, phase="publication",
    )

    # A failed correction must not erase an earlier independently grounded subset.
    partial = deps.verified_partial
    if is_filing_query and val_result.failure_reason in {"figure","cause"} and partial is None:
        from app.grounding.recovery import recover_claims

        partial = recover_claims(grounded_answer, deps.all_retrieved_passages, validator, deps.question)
    if (
        is_filing_query and not val_result.is_valid
        and isinstance(partial, GroundedAnswer) and partial is not grounded_answer
    ):
        checked = validator.validate(
            answer=partial, retrieved_passages=deps.all_retrieved_passages,
            requires_evidence=True, phase="publication",
        )
        if checked.is_valid and checked.verified_citations:
            logger.warning("correction_rejected_using_partial", reason=val_result.failure_reason)
            grounded_answer = partial.model_copy(update={"has_sufficient_evidence": False})
            val_result = checked

    grounded_answer = _publishable_answer(grounded_answer, val_result)

    if is_filing_query and val_result.is_valid:
        if asks_about_urgency(deps.question) or re.search(
            r"\b(?:risk[- ]factor|warnings?|disclosures?|wording)\b", deps.question, re.IGNORECASE
        ):
            filtered = supported_trends(grounded_answer, deps.question)
            if filtered is not grounded_answer:
                val_result = validator.validate(
                    filtered, deps.all_retrieved_passages, requires_evidence=True, phase="publication"
                )
                grounded_answer = _publishable_answer(filtered, val_result)
        gaps = answer_gaps(deps.question, grounded_answer, passages=deps.all_retrieved_passages)
        if gaps:
            grounded_answer = grounded_answer.model_copy(update={
                "has_sufficient_evidence": False,
                "answer": grounded_answer.answer + "\n\n**Partial coverage** — Missing cited support for "
                + ", ".join(gaps) + ".",
            })
        elif grounded_answer.citations and not grounded_answer.has_sufficient_evidence:
            grounded_answer = grounded_answer.model_copy(update={
                "answer": grounded_answer.answer + "\n\n**Partial coverage** — The cited evidence covers only part of this request.",
            })

    followup_suggestions = getattr(grounded_answer, "suggested_followups", []) or []
    req_model_name = model_name or settings.llm_model
    asst_metadata: dict[str, Any] = {
        "model": actual_model_used,
        "requested_model": req_model_name,
        "was_switched": actual_model_used not in {_POLICY, req_model_name},
        "suggested_followups": followup_suggestions,
    }
    if not val_result.is_valid:
        asst_metadata["grounding_failed"] = True
        if val_result.failure_reason:
            asst_metadata["grounding_reason"] = val_result.failure_reason
    return grounded_answer, val_result, asst_metadata


async def orchestrate_turn(
    client: Client,
    thread_id: uuid.UUID,
    user_content: str,
    write: TurnWrite,
    retriever: Retriever | None = None,
    validator: GroundingValidator | None = None,
    agent_override: Any | None = None,
    model_name: str | None = None,
    parent_user_message_id: uuid.UUID | None = None,
) -> TurnResult:
    """Execute a non-streaming turn with database persistence."""
    retriever = retriever or Retriever()
    validator = validator or GroundingValidator(strict=True)
    agent = agent_override or create_document_agent(
        model=get_llm_model(model_name) if model_name else None
    )

    # 2. Classify intent and conditionally run Phase 5 hybrid retrieval
    history_records = await asyncio.to_thread(
        list_messages, client=client, thread_id=thread_id, include_citations=False
    )
    prior_messages = _recent_turns(history_records)
    route = plan_retrieval(user_content, prior_messages)
    is_filing_query = route.is_filing
    initial_passages = await route.retrieve(retriever)

    deps = DocumentAgentDeps(
        retriever=retriever,
        initial_passages=initial_passages,
        intent=route.intent,
        conversation_history=_conversation_history(route, prior_messages),
    )
    # 3. Run PydanticAI Gemini agent with waterfall failover
    agent_result, actual_model_used = await _run_agent_with_failover(
        agent, route.followup or user_content, deps, requested_model_name=model_name
    )
    grounded_answer: GroundedAnswer = agent_result.output

    grounded_answer, val_result, asst_metadata = _prepare_answer(
        grounded_answer, validator, deps, is_filing_query, actual_model_used, model_name
    )
    final_answer_text = grounded_answer.answer
    passage_by_id = {p.chunk_id: p for p in deps.all_retrieved_passages}
    citation_payloads = _citation_rows(grounded_answer, passage_by_id)
    user_msg_id, asst_msg_id, saved_citations = await asyncio.to_thread(
        save_turn, write=write, thread_id=thread_id, parent=parent_user_message_id,
        prompt=user_content, content=final_answer_text, ai_sdk_metadata=asst_metadata,
        citations=citation_payloads,
    )

    return TurnResult(
        user_message_id=user_msg_id,
        assistant_message_id=asst_msg_id,
        answer=grounded_answer,
        validation=val_result,
        citations_saved=saved_citations,
        passages_used=deps.all_retrieved_passages,
    )


def _is_low_information_greeting(text: str) -> bool:
    """Return True if text is a casual greeting, test, or low-information conversational opener."""
    clean = re.sub(r"[^\w\s]", "", text.strip().lower())
    words = clean.split()
    if not words:
        return True

    # 1. Direct greeting starters (e.g. "hi bud", "hey bro", "hello there", "good morning")
    greeting_starters = {
        "hi", "hello", "hey", "howdy", "greetings", "yo", "sup", "whatsup"
    }
    if len(words) <= 8 and (words[0] in greeting_starters or any(w in greeting_starters for w in words[:2])):
        return True

    # 2. Conversational pleasantries, banter, testing, or departure statements
    casual_words = {
        "hi", "hello", "hey", "howdy", "greetings", "good", "morning", "afternoon", "evening",
        "day", "there", "how", "are", "you", "doing", "yo", "sup", "whatsup", "test", "testing",
        "ok", "okay", "bye", "goodbye", "night", "sleep", "thanks", "thank", "all", "got", "it",
        "understood", "makes", "sense", "no", "that", "thats", "now", "fine", "great", "cool",
        "leave", "bud", "buddy", "bro", "dude", "mate", "friend", "man", "sir", "yes", "yeah", "yep"
    }
    filler_words = {"i", "to", "have", "a", "the", "you", "how", "are", "is", "doing", "it", "me", "my", "we"}
    return len(words) <= 8 and all(w in casual_words or w in filler_words for w in words)


def _can_auto_title(title: str | None) -> bool:
    # Saved titles need a stricter test than conversational prompts.
    text = (title or "").strip()
    if text in {"", "Untitled Analysis", "Untitled Thread", "New Thread"}:
        return True
    return text.casefold().rstrip("!?.") in {
        "hi", "hello", "hey", "howdy", "yo", "sup", "greetings",
        "good morning", "good evening", "good afternoon", "ok", "okay", "test",
    }


async def maybe_generate_thread_title(
    current_title: str | None,
    user_content: str,
) -> str | None:
    """Propose a title without modifying the thread before its answer commits."""
    try:
        if not _can_auto_title(current_title):
            return None

        # Fast pre-check: If user prompt is an obvious greeting or casual banter, defer titling immediately
        if _is_low_information_greeting(user_content):
            logger.info("title_deferred")
            return None

        definition = _DEFINITION.fullmatch(user_content.strip())
        if definition:
            topic = definition[1].title().replace("Capex", "CapEx")
            return f"{topic} Definition"

        title_candidates = FALLBACK_MODELS
        clean_title = None

        for candidate_name in title_candidates:
            try:
                model = get_llm_model(candidate_name)
                title_agent: Agent[None, str] = Agent(
                    model=model,
                    output_type=str,
                    system_prompt=(
                        "You are an editor for an SEC equity research system. "
                        "Analyze the user's message to synthesize a concise, professional conversation title.\n\n"
                        "RULES:\n"
                        "1. If the message is a greeting, conversational banter, test, or does NOT ask a substantive question "
                        "(e.g. 'hi bud', 'hey', 'hello there', 'how are you', 'ok leave it i have to sleep', 'test', 'bye', 'thanks'), "
                        "output EXACTLY: UNTITLED\n"
                        "2. If the message asks a substantive financial or research question, synthesize a crisp 3 to 5 word title "
                        "focusing on the company ticker/name and core topic (e.g. 'Amazon FY24 Net Sales', 'Apple Services Gross Margin', 'Nvidia Data Center Growth').\n"
                        "3. Do NOT use quotation marks, punctuation, or generic filler words like 'Analysis of', 'Question about'.\n"
                        "4. Output ONLY the 3-5 word title or UNTITLED."
                    ),
                )
                res = await asyncio.wait_for(title_agent.run(user_content, usage_limits=UsageLimits(request_limit=1)), timeout=2.0)
                raw = res.output.strip().strip('"').strip("'").strip()
                extracted = (raw.splitlines()[0] if raw.splitlines() else raw).strip(".").strip()[:80]

                # LLM Semantic Gate: If the LLM deemed it conversational banter, defer titling
                if not extracted or extracted.upper() == "UNTITLED" or extracted.upper().startswith("UNTITLED"):
                    logger.info("title_skipped")
                    return None

                clean_title = extracted
                break
            except ModelHTTPError as candidate_err:
                if candidate_err.status_code != 404:
                    return None

        if not clean_title:
            return None

        return clean_title
    except (AgentRunError, TimeoutError, TransportError, ModelConfigurationError) as e:
        logger.warning("thread_naming_failed", error_type=type(e).__name__)
        return None


async def stream_orchestrated_turn(
    client: Client,
    thread_id: uuid.UUID,
    user_content: str,
    write: TurnWrite,
    retriever: Retriever | None = None,
    validator: GroundingValidator | None = None,
    agent_override: Any | None = None,
    model_name: str | None = None,
    parent_user_message_id: uuid.UUID | None = None,
    prior_history: list[dict[str, Any]] | None = None,
    retitle: bool = False,
    current_title: str | None = None,
) -> AsyncGenerator[str, None]:
    """Execute turn with progressive technical status updates and stream SSE events to frontend."""
    retriever = retriever or Retriever()
    validator = validator or GroundingValidator(strict=True)
    agent = agent_override or create_document_agent(
        model=get_llm_model(model_name) if model_name else None
    )

    # 0. Multi-turn conversation memory: Fetch prior messages in thread
    if prior_history is None:
        prior_history = await asyncio.to_thread(
            list_messages, client=client, thread_id=thread_id, include_citations=False
        )
    prior_messages = _recent_turns(prior_history)

    route = plan_retrieval(user_content, prior_messages)
    intent = route.intent
    is_filing_query = route.is_filing

    conversation_history_str = _conversation_history(route, prior_messages)

    # Kick off background title generation if thread is untitled
    title_task: asyncio.Task[str | None] | None = None
    if intent not in {"trading_advice_refusal", "clarification"} and (not parent_user_message_id or retitle):
        title_task = asyncio.create_task(
            maybe_generate_thread_title(None if retitle else current_title, user_content)
        )

    try:
        active_llm_name = model_name or settings.llm_model
        target_primary_name = MODEL_ALIASES.get(active_llm_name, active_llm_name)
        llm_display_label = MODEL_DISPLAY_NAMES.get(target_primary_name, target_primary_name)

        # 2. Path-aware status emission and context preparation
        if is_filing_query:
            # Step 1: Hybrid Retrieval
            yield format_ai_sdk_status_part(
                stage="searching",
                title="Concurrent Hybrid Retrieval (FTS + pgvector)",
                message="Embedding query via Google gemini-embedding-001 (768-d). Executing parallel tsvector FTS & pgvector cosine similarity search (<=>) in ThreadPoolExecutor...",
                technical_details={
                    "embedding_model": "Google gemini-embedding-001",
                    "vector_dim": 768,
                    "fts_parser": "websearch_to_tsquery + ts_rank_cd",
                    "concurrency": "ThreadPoolExecutor (2 workers)",
                    "filter_ticker": route.ticker or "All Filings",
                    "filter_fy": route.fiscal_year or "All Years",
                    "conversation_memory": f"{len(prior_messages)} prior turns" if prior_messages else "New Session",
                },
            )

            initial_passages = await route.retrieve(retriever)

            # Step 2: RRF Fusion & Reranking
            yield format_ai_sdk_status_part(
                stage="fusion",
                title="Reciprocal Rank Fusion & Reranking",
                message=f"Fused candidates via RRF (k={DEFAULT_RRF_K}). Selected {len(initial_passages)} ranked passages.",
                technical_details={
                    "algorithm": f"Reciprocal Rank Fusion (k={DEFAULT_RRF_K})",
                    "top_passages": len(initial_passages),
                    "context_expansion": "Ranked chunks only",
                    "storage": "Supabase PostgreSQL (pgvector + tsvector)",
                },
            )

            # Step 3: PydanticAI Reasoning
            yield format_ai_sdk_status_part(
                stage="reasoning",
                title=f"PydanticAI Reasoning with {llm_display_label}",
                message=f"Preparing a draft from the retrieved passages with {llm_display_label}...",
                technical_details={
                    "orchestrator": "PydanticAI v2.52.0",
                    "llm": target_primary_name,
                    "system_prompt": "Meridian Research Trust Directives",
                    "compliance": "Strict corpus grounding, no non-causal speculation",
                },
            )
        else:
            logger.info("Non-filing intent '%s'; proceeding with zero-retrieval context", intent)
            initial_passages = []

            if intent == "general_finance":
                yield format_ai_sdk_status_part(
                    stage="reasoning",
                    title="General finance question",
                    message=f"Preparing a general explanation with {llm_display_label} without searching filings...",
                    technical_details={
                        "domain": "General finance",
                        "scope": "Financial History / Macro / Regulatory Policy",
                        "llm": target_primary_name,
                    },
                )
            elif intent == "analyst_utility":
                yield format_ai_sdk_status_part(
                    stage="reasoning",
                    title="Analyst Utility Suite",
                    message=f"Evaluating analytical formula / financial utility inquiry with {llm_display_label}...",
                    technical_details={
                        "domain": "Analyst Productivity Suite",
                        "utility": "Formulas / Math / Syntax",
                        "llm": target_primary_name,
                    },
                )
            elif intent == "greeting_lifecycle":
                yield format_ai_sdk_status_part(
                    stage="reasoning",
                    title="Meridian Research Session",
                    message="Preparing session response...",
                    technical_details={
                        "mode": "Conversational Lifecycle",
                        "coverage": "5 Issuers (FY21-FY25)",
                        "llm": target_primary_name,
                    },
                )
            else:
                yield format_ai_sdk_status_part(
                    stage="reasoning",
                    title="Checking question scope",
                    message="Checking whether this question is in scope...",
                    technical_details={
                        "compliance": "Meridian Scope Directives",
                        "intent": intent,
                        "llm": target_primary_name,
                    },
                )

        deps = DocumentAgentDeps(
            retriever=retriever,
            initial_passages=initial_passages,
            intent=route.intent,
            conversation_history=conversation_history_str,
        )
        # 3. Run PydanticAI Gemini agent with waterfall failover
        agent_result, actual_model_used = await _run_agent_with_failover(
            agent, route.followup or user_content, deps, requested_model_name=model_name
        )
        grounded_answer: GroundedAnswer = agent_result.output

        # If auto-failover or endpoint aliasing switched models, inform the progress stepper
        was_switched = actual_model_used not in {_POLICY, active_llm_name}
        if was_switched:
            failover_label = MODEL_DISPLAY_NAMES.get(actual_model_used, actual_model_used)
            requested_label = MODEL_DISPLAY_NAMES.get(active_llm_name, active_llm_name)
            if actual_model_used != target_primary_name and not target_primary_name.endswith("-latest"):
                reason = f"Switched from {requested_label} to {failover_label}."
            else:
                reason = f"{requested_label} resolved to {failover_label}."

            yield format_ai_sdk_status_part(
                stage="reasoning",
                title=f"Auto-Routed: {requested_label} → {failover_label}",
                message=reason,
                technical_details={
                    "orchestrator": "PydanticAI Multi-Key Waterfall",
                    "requested_model": requested_label,
                    "active_model": failover_label,
                    "status": "auto_failover_success",
                    "llm": actual_model_used,
                },
            )

        # Step 4: Grounding Validation
        yield format_ai_sdk_status_part(
            stage="validating",
            title="Checking citations" if is_filing_query else "Checking response",
            message=(
                "Checking source IDs, tickers, filing years, citation markers and excerpts..."
                if is_filing_query else "Checking the draft without filing evidence..."
            ),
            technical_details={
                "validator": "GroundingValidator",
                "gate_1": "UUID Provenance Check",
                "gate_2": "Entity / Ticker Consistency",
                "gate_3": "Footnote Marker Synchronization",
                "gate_4": "Lexical Snippet Verification",
                "policy": "Fail-Closed Strict Enforcement",
            },
        )

        grounded_answer, val_result, asst_metadata = _prepare_answer(
            grounded_answer, validator, deps, is_filing_query, actual_model_used, model_name
        )
        final_answer_text = grounded_answer.answer
        passage_by_id = {p.chunk_id: p for p in deps.all_retrieved_passages}
        citation_payloads = _citation_rows(grounded_answer, passage_by_id)
        generated_title = None
        if title_task:
            try:
                generated_title = await asyncio.wait_for(title_task, timeout=4.0)
            except TimeoutError:
                logger.info("title_deferred")
    finally:
        # A consumer can close at any status yield, before the normal title await.
        if title_task is not None and not title_task.done():
            title_task.cancel()
            await asyncio.gather(title_task, return_exceptions=True)
    if retitle and not generated_title:
        generated_title = "Untitled Analysis"
    user_msg_id, asst_msg_id, saved_citations = await asyncio.to_thread(
        save_turn, write=write, thread_id=thread_id, parent=parent_user_message_id,
        prompt=user_content, content=final_answer_text, ai_sdk_metadata=asst_metadata,
        citations=citation_payloads,
        title=generated_title,
    )
    prompt_event = {"type": "user_message", "messageId": str(user_msg_id)}
    yield f"2:[{json.dumps(prompt_event)}]\n"

    # Step 5: Complete status
    if not val_result.is_valid:
        yield format_ai_sdk_status_part(
            stage="complete",
            title="Citation verification failed",
            message="The retrieved evidence could not verify this answer.",
            technical_details={"status": "flagged", "verified_citations": 0},
        )
    elif intent == "clarification":
        yield format_ai_sdk_status_part(
            stage="complete",
            title="Clarification needed",
            message="Specify the company, segment and reporting period to continue.",
            technical_details={"status": "clarification"},
        )
    elif intent.endswith("_refusal"):
        yield format_ai_sdk_status_part(
            stage="complete",
            title="Outside research scope",
            message="This request falls outside the supported research scope.",
            technical_details={"status": "refused"},
        )
    elif not grounded_answer.has_sufficient_evidence and val_result.verified_citations:
        yield format_ai_sdk_status_part(
            stage="complete",
            title="Partial evidence",
            message="The excerpts support only part of the requested analysis.",
            technical_details={"status": "partial_evidence"},
        )
    elif not grounded_answer.has_sufficient_evidence or grounded_answer.refusal_reason:
        yield format_ai_sdk_status_part(
            stage="complete",
            title="Insufficient evidence",
            message="The available evidence does not support an answer.",
            technical_details={"status": "insufficient_evidence"},
        )
    elif is_filing_query:
        yield format_ai_sdk_status_part(
            stage="complete",
            title="Citation checks passed",
            message=f"Citations checked: {len(val_result.verified_citations)}. Open the sources to review the evidence.",
            technical_details={
                "verified_citations": len(val_result.verified_citations),
                "status": "passed",
                "protocol": "AI SDK data stream",
            },
        )
    else:
        yield format_ai_sdk_status_part(
            stage="complete",
            title="Response ready",
            message="This response did not use filing search.",
            technical_details={
                "status": "passed",
                "citations": len(val_result.verified_citations),
                "protocol": "AI SDK data stream",
            },
        )
    # 6.5 Yield model_resolved event so client message header instantly synchronizes
    model_resolved_payload = {
        "type": "model_resolved",
        "groundingFailed": not val_result.is_valid,
        "messageId": str(asst_msg_id),
        "actualModel": actual_model_used,
        "actualModelLabel": MODEL_DISPLAY_NAMES.get(actual_model_used, actual_model_used),
        "requestedModel": active_llm_name,
        "requestedModelLabel": MODEL_DISPLAY_NAMES.get(active_llm_name, active_llm_name),
        "wasSwitched": was_switched,
    }
    yield f"2:[{json.dumps(model_resolved_payload)}]\n"

    # The answer is already validated and saved. Avoid a timer per word.
    chunk_size = 256
    for start in range(0, len(final_answer_text), chunk_size):
        yield format_ai_sdk_text_part(final_answer_text[start : start + chunk_size])

    # 8. Yield enriched citation metadata part for UI drawer & badges
    if saved_citations:
        enriched_citations = []
        expected = {row["citation_index"]: row for row in citation_payloads}
        for cit in saved_citations:
            # Only attach the passage validated for this exact marker.
            row = expected.get(cit.get("citation_index"))
            if not row or str(row["chunk_id"]) != str(cit.get("chunk_id")):
                continue
            passage = passage_by_id[row["chunk_id"]]
            enriched_citations.append(
                {
                    **({"id": str(cit["id"])} if cit.get("id") else {}),
                    "chunk_id": str(row["chunk_id"]),
                    "citation_index": row["citation_index"],
                    "ticker": passage.ticker,
                    "company_name": passage.company_name,
                    "fiscal_year": passage.fiscal_year,
                    "filing_type": passage.filing_type,
                    "filing_date": passage.filing_date,
                    "section": row["section"],
                    "source_url": passage.source_url,
                    "page": passage.page,
                    "snippet": row["snippet"],
                    "full_context_text": passage.text,
                    "is_table": passage.is_table,
                }
            )

        if enriched_citations:
            citation_data = {
                "type": "citations",
                "messageId": str(asst_msg_id),
                "citations": enriched_citations,
            }
            yield f"2:[{json.dumps(citation_data)}]\n"

    if generated_title:
        title_payload = {
            "type": "thread_title", "threadId": str(thread_id), "title": generated_title
        }
        yield f"2:[{json.dumps(title_payload)}]\n"

    # 9.5 Yield suggested follow-up prompts
    followup_suggestions = asst_metadata["suggested_followups"]
    if followup_suggestions:
        followup_payload = {
            "type": "suggested_followups",
            "messageId": str(asst_msg_id),
            "suggestions": followup_suggestions,
        }
        yield f"2:[{json.dumps(followup_payload)}]" + chr(10)

    # 10. Finish stream
    yield format_ai_sdk_finish_part()
