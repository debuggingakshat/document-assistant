"""Unit tests for chat turn orchestrator with mocked dependencies."""

import asyncio
import json
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.models.test import TestModel as FakeModel

from app.assistant.schemas import CitationItem, GroundedAnswer
from app.chat import orchestrator
from app.chat.orchestrator import orchestrate_turn, stream_orchestrated_turn
from app.grounding.validator import GroundingValidator
from app.retrieval.models import RetrievedPassage


@pytest.fixture(autouse=True)
def title_model(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    # Streaming starts a separate title agent even with an injected answer agent.
    factory = MagicMock(return_value=FakeModel(custom_output_text="UNTITLED"))
    monkeypatch.setattr(orchestrator, "get_llm_model", factory)
    return factory


@pytest.fixture
def save(monkeypatch):
    commit = MagicMock(return_value=(uuid.uuid4(), uuid.uuid4(), []))
    monkeypatch.setattr(orchestrator, "save_turn", commit)
    return commit


@pytest.mark.anyio
async def test_generate_title_with_fallback(title_model) -> None:
    title_model.side_effect = [
        ModelHTTPError(404, "missing"),
        FakeModel(custom_output_text='"Apple Services Revenue."'),
    ]

    title = await orchestrator.maybe_generate_thread_title(
        "New Thread", "How much revenue did Apple Services generate in FY2024?"
    )

    assert title == "Apple Services Revenue"
    assert title_model.call_count == 2


def _mock_passage(cid: uuid.UUID) -> RetrievedPassage:
    return RetrievedPassage(
        chunk_id=cid,
        document_id=uuid.uuid4(),
        ticker="AAPL",
        company_name="Apple Inc.",
        fiscal_year=2024,
        filing_type="10-K",
        filing_date="2024-11-01",
        chunk_index=1,
        text="iPhone net sales were $201,183 million in fiscal 2024.",
        full_context_text="iPhone net sales were $201,183 million in fiscal 2024.",
        rrf_score=0.032,
        citation_source="Apple Inc. (AAPL) FY2024 10-K [Item 7. MD&A]",
    )


@pytest.mark.anyio
async def test_orchestrate_turn_flow(save) -> None:
    """Verifies end-to-end turn coordination from user msg to citation persistence."""
    thread_id = uuid.uuid4()
    chunk_id = uuid.uuid4()
    passage = _mock_passage(chunk_id)

    # 1. Mock Supabase client
    mock_client = MagicMock()
    mock_client.table().select().eq().order().order().range().execute.return_value = MagicMock(count=0, data=[])
    # 2. Mock Retriever
    mock_retriever = MagicMock()
    mock_retriever.retrieve.return_value = [passage]

    # 3. Mock Agent
    mock_agent = MagicMock()
    answer = GroundedAnswer(
        answer="Apple reported iPhone revenue of $201,183M [^1].",
        citations=[
            CitationItem(
                chunk_id=chunk_id,
                citation_label="[^1]",
                ticker="AAPL",
                fiscal_year=2024,
                snippet=passage.text,
            )
        ],
        has_sufficient_evidence=True,
    )
    mock_agent_result = MagicMock()
    mock_agent_result.output = answer
    mock_agent_result.data = answer
    mock_agent.run = AsyncMock(return_value=mock_agent_result)

    # 4. Run orchestrator
    result = await orchestrate_turn(
        write=MagicMock(), client=mock_client,
        thread_id=thread_id,
        user_content="What was Apple iPhone sales in 2024?",
        retriever=mock_retriever,
        validator=GroundingValidator(strict=True),
        agent_override=mock_agent,
    )

    assert result.user_message_id == save.return_value[0]
    assert result.assistant_message_id == save.return_value[1]
    assert result.validation.is_valid is True
    assert len(result.validation.verified_citations) == 1
    mock_retriever.retrieve.assert_called_once()
    mock_agent.run.assert_called_once()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("index", "same_chunk"), [(None, True), (1, True), (7, False), (7, True)]
)
async def test_stream_orchestrated_turn(save, index: int | None, same_chunk: bool) -> None:
    """Verifies stream yields text tokens, citation data part, and finish event."""
    thread_id = uuid.uuid4()
    chunk_id = uuid.uuid4()
    passage = _mock_passage(chunk_id)

    passage.source_url = "https://www.sec.gov/Archives/edgar/data/1/2/report.htm"
    passage.page = 8
    passage.full_context_text = "Adjacent chunk. " + passage.text
    row = {"chunk_id": str(chunk_id if same_chunk else uuid.uuid4()), "excerpt": passage.text}
    save.return_value = (uuid.uuid4(), uuid.uuid4(), [row])
    if index is not None:
        row["citation_index"] = index
    mock_client = MagicMock()
    mock_client.table().select().eq().order().order().range().execute.return_value = MagicMock(count=0, data=[])

    mock_retriever = MagicMock()
    mock_retriever.retrieve.return_value = [passage]

    mock_agent = MagicMock()
    answer = GroundedAnswer(
        answer="Apple reported iPhone net sales [^7].",
        citations=[
            CitationItem(
                chunk_id=chunk_id,
                citation_label="[^7]",
                ticker="AAPL",
                fiscal_year=2024,
                snippet=passage.text,
            )
        ],
        has_sufficient_evidence=True,
    )
    mock_agent_result = MagicMock()
    mock_agent_result.output = answer
    mock_agent_result.data = answer
    mock_agent.run = AsyncMock(return_value=mock_agent_result)

    chunks = []
    async for s in stream_orchestrated_turn(
        write=MagicMock(), client=mock_client,
        thread_id=thread_id,
        user_content="Services revenue?",
        retriever=mock_retriever,
        agent_override=mock_agent,
    ):
        chunks.append(s)

    full_stream = "".join(chunks)
    assert '0:"Apple' in full_stream
    if index == 7 and same_chunk:
        event = next(part for part in chunks if part.startswith('2:[{"type": "citations"'))
        citation = json.loads(event[2:])[0]["citations"][0]
        assert citation["citation_index"] == 7
        assert citation["source_url"] == passage.source_url
        assert citation["page"] == 8
        assert citation["full_context_text"] == passage.text
        assert citation["snippet"] == passage.text
        assert not citation.get("id")
    else:
        assert '"type": "citations"' not in full_stream
    assert 'd:{"finishReason": "stop"' in full_stream


@pytest.mark.anyio
async def test_multi_turn_ticker_inheritance(save) -> None:
    """Verifies that follow-up questions inherit the active ticker and context from previous turns."""
    thread_id = uuid.uuid4()
    chunk_id = uuid.uuid4()
    passage = _mock_passage(chunk_id)
    passage.text = passage.full_context_text = "Apple reported lower growth in 2023."

    mock_client = MagicMock()
    # Mock previous messages in thread: Turn 1 was about Apple (AAPL)
    prev_user = {"role": "user", "content": "What was Apple revenue in 2024?"}
    prev_asst = {"role": "assistant", "content": "Apple revenue was $391,035M [^1]."}
    mock_client.table().select().eq().order().order().range().execute.return_value = MagicMock(count=None,
        data=[prev_user, prev_asst]
    )

    mock_retriever = MagicMock()
    mock_retriever.retrieve.return_value = [passage]

    mock_agent = MagicMock()
    answer = GroundedAnswer(
        answer="Comparing to 2023, Apple had lower growth [^1].",
        citations=[
            CitationItem(
                chunk_id=chunk_id,
                citation_label="[^1]",
                ticker="AAPL",
                fiscal_year=2024,
                snippet=passage.text,
            )
        ],
        has_sufficient_evidence=True,
    )
    mock_agent_result = MagicMock()
    mock_agent_result.output = answer
    mock_agent.run = AsyncMock(return_value=mock_agent_result)

    # User asks follow-up with no company name: "How does that compare to 2023?"
    async for _ in stream_orchestrated_turn(
        write=MagicMock(), client=mock_client,
        thread_id=thread_id,
        user_content="How does that compare to 2023?",
        retriever=mock_retriever,
        agent_override=mock_agent,
    ):
        pass

    # Verify retriever inherited AAPL ticker
    call_kwargs = mock_retriever.retrieve.call_args.kwargs
    assert call_kwargs["ticker"] == "AAPL"
    # Verify agent.run received conversation history
    run_call_kwargs = mock_agent.run.call_args.kwargs
    assert "Apple revenue was $391,035M" in run_call_kwargs["deps"].conversation_history


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["new", "edit_first", "retry"])
async def test_stream_educational_concept_query(save, monkeypatch, mode) -> None:
    """Verifies that general educational finance concepts stream correctly without requiring citations."""
    thread_id = uuid.uuid4()

    mock_client = MagicMock()
    mock_client.table().select().eq().order().order().range().execute.return_value = MagicMock(count=None, data=[])
    parent = save.return_value[0] if mode != "new" else None
    title = AsyncMock(return_value="Understanding Capital Budgeting")
    monkeypatch.setattr(orchestrator, "maybe_generate_thread_title", title)

    mock_retriever = MagicMock()
    mock_retriever.retrieve.return_value = []

    mock_agent = MagicMock()
    concept_answer = GroundedAnswer(
        answer=(
            "**Capital budgeting** is the corporate planning process used to evaluate long-term capital investments. "
            "In SEC 10-K filings, these appear under Capital Expenditures in the Statement of Cash Flows. "
            "Would you like to examine CapEx disclosures for Apple, Amazon, Alphabet, Microsoft, or NVIDIA?"
        ),
        citations=[],
        has_sufficient_evidence=True,
        refusal_reason=None,
    )
    mock_agent_result = MagicMock()
    mock_agent_result.output = concept_answer
    mock_agent.run = AsyncMock(return_value=mock_agent_result)

    chunks = []
    async for s in stream_orchestrated_turn(
        write=MagicMock(), client=mock_client,
        thread_id=thread_id,
        user_content="What is capital budgeting?",
        retriever=mock_retriever,
        agent_override=mock_agent,
        parent_user_message_id=parent,
        retitle=mode == "edit_first",
    ):
        chunks.append(s)

    full_stream = "".join(chunks)
    event = next(p for p in chunks if p.startswith('2:[{"type": "user_message"'))
    assert json.loads(event[2:])[0]["messageId"] == str(save.return_value[0])
    assert ('"type": "thread_title"' in full_stream) == (mode != "retry")
    assert title.await_count == (0 if mode == "retry" else 1)
    assert save.call_args.kwargs["parent"] == parent
    assert save.call_args.kwargs["title"] == (None if mode == "retry" else "Understanding Capital Budgeting")
    assert '0:"**Capital' in full_stream
    parts = [json.loads(part[2:]) for part in chunks if part.startswith("0:")]
    assert "".join(parts) == save.call_args.kwargs["content"]
    assert len(parts) == (len("".join(parts)) + 255) // 256
    assert 'd:{"finishReason": "stop"' in full_stream
    # No citations data part should be emitted when citations list is empty
    assert '2:[{"type": "citations"' not in full_stream


@pytest.mark.anyio
async def test_stream_non_financial_query_refusal(save) -> None:
    """Verifies that non-financial out-of-domain queries stream the specialization refusal without error."""
    thread_id = uuid.uuid4()

    mock_client = MagicMock()
    mock_client.table().select().eq().order().order().range().execute.return_value = MagicMock(count=None, data=[])

    mock_retriever = MagicMock()
    mock_retriever.retrieve.return_value = []

    mock_agent = MagicMock()
    refusal_answer = GroundedAnswer(
        answer=(
            "As Meridian Research's Document Assistant, I specialize exclusively in institutional equity research, "
            "SEC 10-K filing analysis, and corporate finance/accounting concepts. I cannot assist with non-financial topics "
            "such as psychology. Please feel free to ask questions regarding corporate finance or SEC 10-K disclosures "
            "for our coverage universe (AAPL, AMZN, GOOGL, MSFT, and NVDA)."
        ),
        citations=[],
        has_sufficient_evidence=False,
        refusal_reason="Out of domain: non-financial topic",
    )
    mock_agent_result = MagicMock()
    mock_agent_result.output = refusal_answer
    mock_agent.run = AsyncMock(return_value=mock_agent_result)

    chunks = []
    async for s in stream_orchestrated_turn(
        write=MagicMock(), client=mock_client,
        thread_id=thread_id,
        user_content="What are the stages of psychological grief?",
        retriever=mock_retriever,
        agent_override=mock_agent,
    ):
        chunks.append(s)

    full_stream = "".join(chunks)
    assert '0:"As ' in full_stream or '0:"As' in full_stream
    assert "psychology" in full_stream
    assert 'd:{"finishReason": "stop"' in full_stream
    assert '2:[{"type": "citations"' not in full_stream


@pytest.mark.anyio
async def test_maybe_generate_thread_title_deferred_for_greetings(title_model) -> None:
    """Verifies that greetings defer titling, while real financial inquiries auto-name the thread."""
    from app.chat.orchestrator import (
        _is_low_information_greeting,
        maybe_generate_thread_title,
    )

    # 1. Unit check for greeting detector
    assert _is_low_information_greeting("hi") is True
    assert _is_low_information_greeting("hi bud") is True
    assert _is_low_information_greeting("hey bro") is True
    assert _is_low_information_greeting("hi how are you") is True
    assert _is_low_information_greeting("Hello there!") is True
    assert _is_low_information_greeting("good morning") is True
    assert _is_low_information_greeting("ok leave it i have to sleep") is True
    assert _is_low_information_greeting("What was Microsoft Azure revenue in FY24?") is False
    assert _is_low_information_greeting("is it renaissance or rennaissance?") is False

    assert await maybe_generate_thread_title("Untitled Analysis", "hi how are you") is None
    assert await maybe_generate_thread_title("Apple FY24 iPhone Sales", "Google TAC?") is None
    assert await maybe_generate_thread_title("What were AWS sales...", "hi bud") is None
    title_model.assert_not_called()


# ===========================================================================
# ROUTING, BROADENED FINANCE COVERAGE, & TICKER INHERITANCE TRANSITION TESTS
# ===========================================================================

def test_all_15_benchmark_queries_select_covered_filing_rag_route() -> None:
    """Regression Gate: All 15 retrieval benchmark queries MUST strictly select the covered-filing RAG path."""
    import sys
    from pathlib import Path

    from app.chat.orchestrator import _classify_query_intent

    # Import BENCHMARK_QUERIES dynamically
    scripts_path = Path(__file__).resolve().parents[2] / "scripts"
    if str(scripts_path) not in sys.path:
        sys.path.insert(0, str(scripts_path))
    from run_eval_benchmark import BENCHMARK_QUERIES

    assert len(BENCHMARK_QUERIES) == 15, "Expected 15 benchmark queries"

    for eq in BENCHMARK_QUERIES:
        intent = _classify_query_intent(eq.query, [])
        assert intent == "sec_filing_rag", (
            f"Benchmark query Q{eq.id} '{eq.query}' failed to select 'sec_filing_rag' route! Got: '{intent}'"
        )


def test_6_gate_query_classification_matrix() -> None:
    """Verifies that the 6-gate routing classifier accurately partitions queries without regression."""
    from app.chat.orchestrator import _classify_query_intent

    prior_apple = [{"role": "user", "content": "What was Apple revenue in 2024?"}]

    # Gate 1: Trading advice refusal
    assert _classify_query_intent("Should I buy NVDA?", []) == "trading_advice_refusal"
    assert _classify_query_intent("What is your price target for Apple stock?", []) == "trading_advice_refusal"

    # Gate 2: Unindexed issuer boundary
    assert _classify_query_intent("What was Tesla's FY2024 gross margin?", []) == "unindexed_issuer_refusal"
    assert _classify_query_intent("Summarize Netflix's 10-K", []) == "unindexed_issuer_refusal"

    # Gate 3: Covered issuer filing questions (explicit, comparative, and mixed)
    assert _classify_query_intent("What was Apple's Services revenue in its FY2024 10-K?", []) == "sec_filing_rag"
    assert _classify_query_intent("Compare Microsoft and Amazon's reported results", []) == "sec_filing_rag"
    assert _classify_query_intent("How did inflation affect Microsoft's reported margins, and what is inflation?", []) == "sec_filing_rag"
    assert _classify_query_intent("Services revenue?", []) == "sec_filing_rag"

    # Gate 4: Analyst utilities & greetings
    assert _classify_query_intent("How do I calculate XIRR in Excel?", []) == "analyst_utility"
    assert _classify_query_intent("is it renaissance or rennaissance?", []) == "analyst_utility"
    assert _classify_query_intent("convert 75 bps to percentage", []) == "analyst_utility"
    assert _classify_query_intent("hi how are you", []) == "greeting_lifecycle"
    assert _classify_query_intent("all good", []) == "greeting_lifecycle"
    assert _classify_query_intent("bye", []) == "greeting_lifecycle"

    # Gate 5: Substantive General Finance & Financial History
    assert _classify_query_intent("What caused the 2008 financial crisis, and how did political decisions affect the response?", []) == "general_finance"
    assert _classify_query_intent("Explain the Enron accounting scandal", []) == "general_finance"
    assert _classify_query_intent("What caused the 1987 market crash?", []) == "general_finance"
    assert _classify_query_intent("Explain Dodd-Frank Wall Street Reform Act", []) == "general_finance"
    assert _classify_query_intent("What is capital budgeting?", []) == "general_finance"

    # Ticker inheritance separation test:
    # After an Apple conversation, filing follow-up inherits ticker, but general finance DOES NOT!
    assert _classify_query_intent("How did that compare with 2023?", prior_apple) == "sec_filing_rag_inherited"
    assert _classify_query_intent("What about their operating margins?", prior_apple) == "sec_filing_rag_inherited"
    assert _classify_query_intent("What caused the 2008 financial crisis, and how did political decisions affect the response?", prior_apple) == "general_finance"
    assert _classify_query_intent("Explain the Enron accounting scandal", prior_apple) == "general_finance"

    # Gate 6: Genuinely out-of-domain
    assert _classify_query_intent("Who was the first emperor of Rome?", []) == "out_of_domain_refusal"
    assert _classify_query_intent("How do I bake chocolate chip cookies?", []) == "out_of_domain_refusal"


@pytest.mark.anyio
async def test_clean_transition_from_company_to_general_finance(save) -> None:
    """Verifies that asking about the 2008 crisis after discussing Apple does NOT inherit AAPL ticker or pollute retrieval."""
    thread_id = uuid.uuid4()

    mock_client = MagicMock()
    # Prior thread history: Turn 1 was about Apple (AAPL)
    prev_user = {"role": "user", "content": "What was Apple revenue in 2024?"}
    prev_asst = {"role": "assistant", "content": "Apple revenue was $391,035M [^1]."}
    mock_client.table().select().eq().order().order().range().execute.return_value = MagicMock(count=None,
        data=[prev_user, prev_asst]
    )

    mock_retriever = MagicMock()

    mock_agent = MagicMock()
    crisis_answer = GroundedAnswer(
        answer=(
            "The **2008 Global Financial Crisis** was precipitated by the collapse of the U.S. subprime housing market, "
            "widespread securitization of high-risk mortgages into Collateralized Debt Obligations (CDOs), and extreme leverage. "
            "Political and regulatory decisions shaped the response through the Troubled Asset Relief Program (TARP), "
            "emergency Federal Reserve liquidity facilities, and the subsequent passage of the Dodd-Frank Act."
        ),
        citations=[],
        has_sufficient_evidence=True,
        refusal_reason=None,
    )
    mock_agent_result = MagicMock()
    mock_agent_result.output = crisis_answer
    mock_agent.run = AsyncMock(return_value=mock_agent_result)

    chunks = []
    async for s in stream_orchestrated_turn(
        write=MagicMock(), client=mock_client,
        thread_id=thread_id,
        user_content="What caused the 2008 financial crisis, and how did political decisions affect the response?",
        retriever=mock_retriever,
        agent_override=mock_agent,
    ):
        chunks.append(s)

    full_stream = "".join(chunks)

    # 1. Retriever should NOT have been called with AAPL!
    assert mock_retriever.retrieve.call_count == 0, "Retriever should not be called for general finance questions"

    assert "General finance question" in full_stream
    assert "Checking citations" not in full_stream
    assert "Response Verified" not in full_stream
    assert "without searching filings" in full_stream
    assert "Concurrent Hybrid Retrieval" not in full_stream

    # 3. Stream should finish cleanly without citations event
    assert '2:[{"type": "citations"' not in full_stream
    assert 'd:{"finishReason": "stop"' in full_stream
    parts = [json.loads(part[2:]) for part in chunks if part.startswith("0:")]
    assert "".join(parts) == save.call_args.kwargs["content"]
    assert len(parts) == (len("".join(parts)) + 255) // 256


@pytest.mark.anyio
async def test_stream_mixed_query_microsoft_and_inflation(save) -> None:
    """Verifies that mixed inquiries (Microsoft margins + inflation concept) route to 10-K RAG, cite Microsoft disclosures, and explain inflation."""
    thread_id = uuid.uuid4()
    chunk_id = uuid.uuid4()
    p = RetrievedPassage(
        chunk_id=chunk_id,
        document_id=uuid.uuid4(),
        ticker="MSFT",
        company_name="Microsoft Corporation",
        fiscal_year=2024,
        filing_type="10-K",
        filing_date="2024-07-30",
        chunk_index=1,
        text="Operating income was $109,433 million for fiscal year 2024.",
        full_context_text="Operating income was $109,433 million for fiscal year 2024.",
        rrf_score=0.032,
        citation_source="Microsoft Corporation (MSFT) FY2024 10-K [Item 7. MD&A]",
    )

    mock_client = MagicMock()
    mock_client.table().select().eq().order().order().range().execute.return_value = MagicMock(count=None, data=[])

    mock_retriever = MagicMock()
    mock_retriever.retrieve.return_value = [p]

    mock_agent = MagicMock()
    save.return_value = (uuid.uuid4(), uuid.uuid4(), [{"chunk_id": chunk_id, "citation_index": 1}])
    mixed_answer = GroundedAnswer(
        answer=(
            "In fiscal year 2024, Microsoft reported operating income of $109,433 million [^1], expanding operating margins. "
            "Inflation is the macroeconomic rate at which the general level of prices for goods and services rises, eroding purchasing power."
        ),
        citations=[
            CitationItem(
                chunk_id=chunk_id,
                citation_label="[^1]",
                ticker="MSFT",
                fiscal_year=2024,
                snippet="$109,433 million",
            )
        ],
        has_sufficient_evidence=True,
    )
    mock_agent_result = MagicMock()
    mock_agent_result.output = mixed_answer
    mock_agent.run = AsyncMock(return_value=mock_agent_result)

    chunks = []
    async for s in stream_orchestrated_turn(
        write=MagicMock(), client=mock_client,
        thread_id=thread_id,
        user_content="How did inflation affect Microsoft's reported margins, and what is inflation?",
        retriever=mock_retriever,
        agent_override=mock_agent,
    ):
        chunks.append(s)

    full_stream = "".join(chunks)

    # 1. Filing retrieval was triggered for MSFT
    assert mock_retriever.retrieve.call_count == 1
    call_kwargs = mock_retriever.retrieve.call_args.kwargs
    assert call_kwargs["ticker"] == "MSFT"

    assert "Checking citations" in full_stream
    assert "Pipeline Verified" not in full_stream

    # 3. Verified citation for Microsoft should be streamed
    assert '2:[{"type": "citations"' in full_stream
    assert "MSFT" in full_stream
    assert 'd:{"finishReason": "stop"' in full_stream


@pytest.mark.anyio
async def test_stream_orchestrated_turn_yields_suggested_followups(save) -> None:
    """Verifies that suggested_followups in GroundedAnswer are yielded via SSE and stored in metadata."""
    thread_id = uuid.uuid4()
    mock_client = MagicMock()
    mock_client.table().select().eq().order().order().range().execute.return_value = MagicMock(count=None, data=[])
    passage = _mock_passage(uuid.uuid4()).model_copy(
        update={
            "ticker": "MSFT",
            "company_name": "Microsoft Corporation",
            "citation_source": "Microsoft (MSFT) FY2024 10-K",
            "text": "Microsoft Cloud revenue grew 23% in fiscal year 2024.",
            "full_context_text": "Microsoft Cloud revenue grew 23% in fiscal year 2024.",
        }
    )

    mock_retriever = MagicMock()
    mock_retriever.retrieve.return_value = [passage]

    expected_followups = [
        "What were Microsoft's Cloud gross margins in FY2024?",
        "How did Azure CapEx compare to Google Cloud in 2024?",
        "What was the total Remaining Performance Obligation (RPO)?",
    ]

    mock_agent = MagicMock()
    test_answer = GroundedAnswer(
        answer="Microsoft Cloud revenue grew 23% in fiscal year 2024 [^1].",
        citations=[
            CitationItem(
                chunk_id=passage.chunk_id,
                ticker=passage.ticker,
                fiscal_year=passage.fiscal_year,
                citation_label="[^1]",
                snippet=passage.text,
            )
        ],
        has_sufficient_evidence=True,
        suggested_followups=expected_followups,
    )
    mock_agent_result = MagicMock()
    mock_agent_result.output = test_answer
    mock_agent.run = AsyncMock(return_value=mock_agent_result)

    chunks = []
    async for s in stream_orchestrated_turn(
        write=MagicMock(), client=mock_client,
        thread_id=thread_id,
        user_content="What was Microsoft Cloud revenue in 2024?",
        retriever=mock_retriever,
        agent_override=mock_agent,
    ):
        chunks.append(s)

    full_stream = "".join(chunks)

    assistant = save.call_args.kwargs
    assert assistant["ai_sdk_metadata"]["suggested_followups"] == expected_followups
    # Verify suggested_followups SSE event is yielded
    assert '2:[{"type": "suggested_followups"' in full_stream
    assert expected_followups[0] in full_stream
    assert expected_followups[1] in full_stream
    assert expected_followups[2] in full_stream


@pytest.mark.anyio
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("valid", [False, True])
async def test_quote_survives_or_is_withheld_before_publication(
    save, monkeypatch, stream, valid
):
    passage = _mock_passage(uuid.uuid4())
    passage.full_context_text += (
        "\n[... Next Chunk 2 ...]\nOther revenue was $88 billion."
    )
    snippet = "iPhone net sales" if valid else "iPhone net sales were $999,999 million"
    answer = GroundedAnswer(
        answer="Reported iPhone sales [^1]."
        if valid
        else "iPhone net sales were $999,999 million [^1].",
        citations=[
            CitationItem(
                chunk_id=passage.chunk_id,
                ticker="AAPL",
                fiscal_year=2024,
                citation_label="[^1]",
                snippet=snippet,
            )
        ],
        suggested_followups=[] if valid else ["Explain $999,999"],
    )
    if not valid:
        # Even a valid second citation must not be published with a rejected draft.
        answer.answer += " See also [^2]."
        answer.citations.append(
            answer.citations[0].model_copy(
                update={"citation_label": "[^2]", "snippet": passage.text}
            )
        )
    monkeypatch.setattr(orchestrator, "list_messages", lambda **kwargs: [])
    save.return_value = (uuid.uuid4(), uuid.uuid4(), [{"chunk_id": passage.chunk_id, "citation_index": 1}])
    retriever = MagicMock()
    retriever.retrieve.return_value = [passage]
    agent = MagicMock(run=AsyncMock(return_value=MagicMock(output=answer)))
    args = {
        "write": MagicMock(),
        "client": MagicMock(),
        "thread_id": uuid.uuid4(),
        "user_content": "Apple iPhone sales in 2024?",
        "retriever": retriever,
        "agent_override": agent,
    }
    if stream:
        output = "".join([part async for part in stream_orchestrated_turn(**args)])
    else:
        result = await orchestrate_turn(**args)
        output = result.answer.model_dump_json()
        assert result.validation.is_valid == valid
    saved = save.call_args.kwargs
    assert "999,999" not in output + str(saved)
    if valid:
        assert save.call_args.kwargs["citations"][0]["snippet"] == snippet
        assert snippet in output
        assert "$88 billion" not in save.call_args.kwargs["citations"][0]["snippet"]
    else:
        assert not save.call_args.kwargs["citations"]
        assert "could not verify" in saved["content"].lower()
        assert "Citation checks passed" not in output
        assert '"type": "citations"' not in output


@pytest.mark.anyio
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(
    ("prompt", "reply", "refusal", "allowed"),
    [
        ("What is inflation?", "Rejected [^9].", False, False),
        ("What is inflation?", "Rejected [^x].", True, False),
        ("Microsoft revenue in 2024?", "It grew significantly.", False, False),
        ("What about 2023?", "It reached $800 million.", False, False),
        (
            "What is inflation?",
            "Inflation measures price growth. Apple reported rising costs.",
            False,
            False,
        ),
        (
            "Define operating margin.",
            "Operating margin is operating income divided by revenue.",
            False,
            True,
        ),
        (
            "What was Apple revenue?",
            "The available filings do not disclose that figure.",
            True,
            True,
        ),
    ],
)
async def test_turn_evidence_policy(
    save, monkeypatch, stream, prompt, reply, refusal, allowed
):
    history = [{"role": "user", "content": "What were Apple's net sales?"}]
    monkeypatch.setattr(orchestrator, "list_messages", lambda **kwargs: history)
    retriever = MagicMock()
    retriever.retrieve.return_value = []
    answer = GroundedAnswer(
        answer=reply,
        has_sufficient_evidence=not refusal,
        suggested_followups=[] if allowed else ["Rejected suggestion"],
    )
    args = {
        "write": MagicMock(),
        "client": MagicMock(),
        "thread_id": uuid.uuid4(),
        "user_content": prompt,
        "retriever": retriever,
        "agent_override": MagicMock(
            run=AsyncMock(return_value=MagicMock(output=answer))
        ),
    }
    if stream:
        parts = [part async for part in stream_orchestrated_turn(**args)]
        output = "".join(parts)
        if not allowed:
            assert "Rejected" not in output
            assert '"groundingFailed": true' in output
            assert '"type": "citations"' not in output
        if refusal and allowed:
            assert "Insufficient evidence" in output
            assert "Citation checks passed" not in output
        streamed = "".join(json.loads(p[2:]) for p in parts if p.startswith("0:"))
        assert streamed == save.call_args.kwargs["content"]
        assert any("Citation verification failed" in part for part in parts) == (
            not allowed
        )
    else:
        result = await orchestrate_turn(**args)
        assert result.validation.is_valid == allowed
    assert (save.call_args.kwargs["content"] == reply) == allowed
    if not allowed:
        saved = save.call_args.kwargs
        assert "could not verify" in saved["content"]
        assert saved["ai_sdk_metadata"]["grounding_failed"]
        assert not saved["ai_sdk_metadata"]["suggested_followups"]


def test_short_definition_after_filing_question():
    history = [{"role": "user", "content": "Microsoft revenue?"}]
    assert orchestrator._classify_query_intent(
        "Define operating margin in one sentence.", history
    ) == "general_finance"


@pytest.mark.anyio
@pytest.mark.parametrize("corrected", [True, False])
async def test_one_correction_before_saving_a_filing_answer(save, monkeypatch, corrected):
    from pydantic_ai.messages import ModelResponse, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    from app.assistant.agent import create_document_agent

    passage = _mock_passage(uuid.uuid4())
    attempts = []

    def respond(messages, info):
        attempts.append(len(messages))
        good = corrected and len(attempts) == 2
        payload = {
            "answer": [{"text": "Apple reported iPhone sales of $201,183 million.", "citation_ids": [1]}],
            "citations": [{
                "chunk_id": str(passage.chunk_id),
                "citation_id": 1,
                "ticker": "AAPL",
                "fiscal_year": 2024,
                "snippet": passage.text if good else "invented quote",
            }],
        }
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, payload)])

    agent = create_document_agent(model=FunctionModel(respond))
    retriever = MagicMock()
    retriever.retrieve.return_value = [passage]
    monkeypatch.setattr(orchestrator, "list_messages", lambda **kwargs: [])
    result = await orchestrate_turn(
        write=MagicMock(), client=MagicMock(), thread_id=uuid.uuid4(), user_content="Apple iPhone sales in 2024?",
        retriever=retriever, agent_override=agent,
    )
    assert len(attempts) == 2
    assert save.call_count == 1
    assert result.validation.is_valid == corrected
    assert ("201,183" in save.call_args.kwargs["content"]) == corrected
    if corrected:
        assert save.call_args.kwargs["content"].endswith("million [^1].")
        assert [row["citation_index"] for row in save.call_args.kwargs["citations"]] == [1]
    else:
        assert save.call_args.kwargs["citations"] == []


def test_year_only_followup_preserves_metrics_but_not_comparison_requests():
    prior = [{"role": "user", "content": "What were Apple iPhone and Services sales in fiscal 2024?"}]
    assert orchestrator._year_followup("What about 2023?", prior, "AAPL") == (
        "What were Apple iPhone and Services sales in fiscal 2023?"
    )
    assert orchestrator._year_followup("Compare with 2023?", prior, "AAPL") is None
    assert orchestrator._year_followup("What about 2023?", prior, "MSFT") is None
    prior[0]["content"] = "Compare Apple sales in 2022 and 2024."
    assert orchestrator._year_followup("What about 2023?", prior, "AAPL") is None


@pytest.mark.anyio
async def test_definition_title_after_first_edit(title_model):
    title = orchestrator.maybe_generate_thread_title
    assert await title("Untitled Analysis", "Define gross margin in one sentence.") == "Gross Margin Definition"
    assert await title(None, "Define operating margin in one sentence.") == "Operating Margin Definition"
    assert await title("Saved title", "Define operating margin.") is None
    assert await title(None, "hello") is None
    title_model.assert_not_called()


@pytest.mark.anyio
async def test_sync_retrieval_runs_off_event_loop():
    from threading import get_ident

    class SyncRetriever:
        def retrieve(self, **kwargs):
            return [get_ident()]

    result = await orchestrator._execute_retrieval(SyncRetriever(), "sales", None, None)
    assert result[0] != get_ident()


@pytest.mark.anyio
async def test_title_only_defers_expected_failures(title_model):
    title_model.side_effect = TimeoutError()
    assert await orchestrator.maybe_generate_thread_title(None, "Apple sales?") is None
    title_model.side_effect = TypeError("unexpected bug")
    with pytest.raises(TypeError):
        await orchestrator.maybe_generate_thread_title(None, "Apple sales?")


@pytest.mark.anyio
@pytest.mark.parametrize("title", ["History of Apple", "Supply chain risks", "Testing margins", "Forecast..."])
async def test_named_thread_keeps_title(save, title_model, title):
    agent = MagicMock(run=AsyncMock(return_value=MagicMock(
        output=GroundedAnswer(answer="Gross margin measures profitability.")
    )))
    stream = stream_orchestrated_turn(
        write=MagicMock(), client=MagicMock(), thread_id=uuid.uuid4(),
        user_content="Define gross margin.", current_title=title, prior_history=[],
        retriever=MagicMock(), agent_override=agent,
    )
    assert "thread_title" not in "".join([part async for part in stream])
    assert save.call_args.kwargs["title"] is None
    title_model.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["close", "api_close", "failure", "cancel"])
async def test_title_stops_with_stream(save, monkeypatch, mode):
    from app.api.chat import _safe_stream

    started = asyncio.Event()
    stopped = asyncio.Event()
    running = asyncio.Event()

    async def blocked_title(*args):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    async def answer(*args, **kwargs):
        running.set()
        if mode == "failure":
            raise RuntimeError("model failed")
        await asyncio.Event().wait()

    monkeypatch.setattr(orchestrator, "maybe_generate_thread_title", blocked_title)
    monkeypatch.setattr(orchestrator, "_run_agent_with_failover", answer)
    producer = stream_orchestrated_turn(
        write=MagicMock(), client=MagicMock(), thread_id=uuid.uuid4(),
        user_content="Define gross margin.", prior_history=[],
        retriever=MagicMock(), agent_override=MagicMock(),
    )
    stream = _safe_stream(producer) if mode == "api_close" else producer
    await anext(stream)
    await asyncio.wait_for(started.wait(), 1)
    if mode == "failure":
        with pytest.raises(RuntimeError, match="model failed"):
            await anext(stream)
    elif mode == "cancel":
        task = asyncio.create_task(anext(stream))
        await asyncio.wait_for(running.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        await stream.aclose()
    assert stopped.is_set()
    save.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("title", [None, "Untitled Analysis", "Hello!", "Good morning"])
async def test_placeholder_or_greeting_can_receive_title(title_model, title):
    assert await orchestrator.maybe_generate_thread_title(
        title, "Define gross margin."
    ) == "Gross Margin Definition"
    title_model.assert_not_called()
