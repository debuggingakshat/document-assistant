"""Unit tests for chat turn orchestrator with mocked dependencies."""

import json
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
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


@pytest.mark.anyio
async def test_generate_title_with_fallback(title_model, monkeypatch) -> None:
    client = MagicMock()
    thread_id = uuid.uuid4()
    monkeypatch.setattr(orchestrator, "get_thread", lambda *_: {"title": "New Thread"})
    update = MagicMock()
    monkeypatch.setattr(orchestrator, "update_thread", update)
    title_model.side_effect = [
        RuntimeError("unavailable"),
        FakeModel(custom_output_text='"Apple Services Revenue."'),
    ]

    title = await orchestrator.maybe_generate_thread_title(
        client, thread_id, "How much revenue did Apple Services generate in FY2024?"
    )

    assert title == "Apple Services Revenue"
    assert title_model.call_count == 2
    update.assert_called_once_with(client, thread_id, title=title)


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
async def test_orchestrate_turn_flow() -> None:
    """Verifies end-to-end turn coordination from user msg to citation persistence."""
    thread_id = uuid.uuid4()
    chunk_id = uuid.uuid4()
    passage = _mock_passage(chunk_id)

    # 1. Mock Supabase client
    mock_client = MagicMock()
    # Mock insert user message
    mock_user_msg = {
        "id": str(uuid.uuid4()),
        "thread_id": str(thread_id),
        "role": "user",
    }
    mock_asst_msg = {
        "id": str(uuid.uuid4()),
        "thread_id": str(thread_id),
        "role": "assistant",
    }
    mock_client.table().insert().execute.side_effect = [
        MagicMock(data=[mock_user_msg]),  # user message insert
        MagicMock(data=[mock_asst_msg]),  # asst message insert
        MagicMock(data=[{"id": str(uuid.uuid4())}]),  # citations insert
    ]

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
        client=mock_client,
        thread_id=thread_id,
        user_content="What was Apple iPhone sales in 2024?",
        retriever=mock_retriever,
        validator=GroundingValidator(strict=True),
        agent_override=mock_agent,
    )

    assert result.user_message_id == uuid.UUID(mock_user_msg["id"])
    assert result.assistant_message_id == uuid.UUID(mock_asst_msg["id"])
    assert result.validation.is_valid is True
    assert len(result.validation.verified_citations) == 1
    mock_retriever.retrieve.assert_called_once()
    mock_agent.run.assert_called_once()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("index", "same_chunk"), [(None, True), (1, True), (7, False), (7, True)]
)
async def test_stream_orchestrated_turn(index: int | None, same_chunk: bool) -> None:
    """Verifies stream yields text tokens, citation data part, and finish event."""
    thread_id = uuid.uuid4()
    chunk_id = uuid.uuid4()
    passage = _mock_passage(chunk_id)

    passage.source_url = "https://www.sec.gov/Archives/edgar/data/1/2/report.htm"
    passage.page = 8
    row = {"chunk_id": str(chunk_id if same_chunk else uuid.uuid4()), "excerpt": passage.text}
    if index is not None:
        row["citation_index"] = index
    mock_client = MagicMock()
    mock_user_msg = {"id": str(uuid.uuid4())}
    mock_asst_msg = {"id": str(uuid.uuid4())}
    mock_client.table().insert().execute.side_effect = [
        MagicMock(data=[mock_user_msg]),
        MagicMock(data=[mock_asst_msg]),
        MagicMock(data=[row]),
    ]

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
        client=mock_client,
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
        assert citation["full_context_text"] == passage.full_context_text
        assert citation["snippet"] == passage.text
        assert not citation.get("id")
    else:
        assert '"type": "citations"' not in full_stream
    assert 'd:{"finishReason": "stop"' in full_stream


@pytest.mark.anyio
async def test_multi_turn_ticker_inheritance() -> None:
    """Verifies that follow-up questions inherit the active ticker and context from previous turns."""
    thread_id = uuid.uuid4()
    chunk_id = uuid.uuid4()
    passage = _mock_passage(chunk_id)
    passage.text = passage.full_context_text = "Apple reported lower growth in 2023."

    mock_client = MagicMock()
    # Mock previous messages in thread: Turn 1 was about Apple (AAPL)
    prev_user = {"role": "user", "content": "What was Apple revenue in 2024?"}
    prev_asst = {"role": "assistant", "content": "Apple revenue was $391,035M [^1]."}
    mock_client.table().select().eq().order().execute.return_value = MagicMock(
        data=[prev_user, prev_asst]
    )
    mock_client.table().insert().execute.side_effect = [
        MagicMock(data=[{"id": str(uuid.uuid4())}]),
        MagicMock(data=[{"id": str(uuid.uuid4())}]),
        MagicMock(data=[{"id": str(uuid.uuid4())}]),
    ]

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
        client=mock_client,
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
async def test_stream_educational_concept_query(monkeypatch, mode) -> None:
    """Verifies that general educational finance concepts stream correctly without requiring citations."""
    thread_id = uuid.uuid4()

    mock_client = MagicMock()
    mock_client.table().select().eq().order().execute.return_value = MagicMock(data=[])
    mock_user_msg = {"id": str(uuid.uuid4())}
    mock_asst_msg = {"id": str(uuid.uuid4())}
    parent = uuid.UUID(mock_user_msg["id"]) if mode != "new" else None
    title = AsyncMock(return_value="Understanding Capital Budgeting")
    monkeypatch.setattr(orchestrator, "maybe_generate_thread_title", title)
    inserts = [mock_asst_msg] if parent else [mock_user_msg, mock_asst_msg]
    mock_client.table().insert().execute.side_effect = [MagicMock(data=[m]) for m in inserts]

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
        client=mock_client,
        thread_id=thread_id,
        user_content="What is capital budgeting?",
        retriever=mock_retriever,
        agent_override=mock_agent,
        parent_user_message_id=parent,
        retitle=mode == "edit_first",
    ):
        chunks.append(s)

    full_stream = "".join(chunks)
    assert json.loads(chunks[0][2:]) == [
        {"type": "user_message", "messageId": mock_user_msg["id"]}
    ]
    assert ('"type": "thread_title"' in full_stream) == (mode != "retry")
    assert title.await_count == (0 if mode == "retry" else 1)
    saved = mock_client.table().insert.call_args.args[0]
    assert saved["ai_sdk_metadata"]["parent_user_message_id"] == mock_user_msg["id"]
    assert '0:"**Capital' in full_stream
    assert '0:"Capital ' in full_stream and '0:"Expenditures ' in full_stream
    assert 'd:{"finishReason": "stop"' in full_stream
    # No citations data part should be emitted when citations list is empty
    assert '2:[{"type": "citations"' not in full_stream


@pytest.mark.anyio
async def test_stream_non_financial_query_refusal() -> None:
    """Verifies that non-financial out-of-domain queries stream the specialization refusal without error."""
    thread_id = uuid.uuid4()

    mock_client = MagicMock()
    mock_client.table().select().eq().order().execute.return_value = MagicMock(data=[])
    mock_user_msg = {"id": str(uuid.uuid4())}
    mock_asst_msg = {"id": str(uuid.uuid4())}
    mock_client.table().insert().execute.side_effect = [
        MagicMock(data=[mock_user_msg]),
        MagicMock(data=[mock_asst_msg]),
    ]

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
        client=mock_client,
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

    thread_id = uuid.uuid4()
    mock_client = MagicMock()

    # 2. When user sends "hi how are you" in an untitled thread -> deferred (returns None)
    mock_client.table().select().eq().maybe_single().execute.return_value = MagicMock(
        data={"id": str(thread_id), "title": "Untitled Analysis"}
    )
    title_res = await maybe_generate_thread_title(
        client=mock_client,
        thread_id=thread_id,
        user_content="hi how are you",
    )
    assert title_res is None

    # 3. When thread already has a good title ("Apple iPhone Sales") -> returns None (does not overwrite)
    mock_client.table().select().eq().maybe_single().execute.return_value = MagicMock(
        data={"id": str(thread_id), "title": "Apple FY24 iPhone Sales"}
    )
    title_res_locked = await maybe_generate_thread_title(
        client=mock_client,
        thread_id=thread_id,
        user_content="What were Google TAC expenses in 2024?",
    )
    assert title_res_locked is None

    # 4. When thread has a legacy truncated title ending in "..." -> it is eligible for upgrade
    mock_client.table().select().eq().maybe_single().execute.return_value = MagicMock(
        data={"id": str(thread_id), "title": "What were AWS net sales and operating income in 2023 an..."}
    )
    title_res_ellipsis_greeting = await maybe_generate_thread_title(
        client=mock_client,
        thread_id=thread_id,
        user_content="hi bud",
    )
    assert title_res_ellipsis_greeting is None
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
async def test_clean_transition_from_company_to_general_finance() -> None:
    """Verifies that asking about the 2008 crisis after discussing Apple does NOT inherit AAPL ticker or pollute retrieval."""
    thread_id = uuid.uuid4()

    mock_client = MagicMock()
    # Prior thread history: Turn 1 was about Apple (AAPL)
    prev_user = {"role": "user", "content": "What was Apple revenue in 2024?"}
    prev_asst = {"role": "assistant", "content": "Apple revenue was $391,035M [^1]."}
    mock_client.table().select().eq().order().execute.return_value = MagicMock(
        data=[prev_user, prev_asst]
    )
    mock_client.table().insert().execute.side_effect = [
        MagicMock(data=[{"id": str(uuid.uuid4())}]),
        MagicMock(data=[{"id": str(uuid.uuid4())}]),
    ]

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
        client=mock_client,
        thread_id=thread_id,
        user_content="What caused the 2008 financial crisis, and how did political decisions affect the response?",
        retriever=mock_retriever,
        agent_override=mock_agent,
    ):
        chunks.append(s)

    full_stream = "".join(chunks)

    # 1. Retriever should NOT have been called with AAPL!
    assert mock_retriever.retrieve.call_count == 0, "Retriever should not be called for general finance questions"

    # 2. Status message should transparently state Institutional Financial Synthesis (not 10-K hybrid retrieval)
    assert "Institutional Financial Synthesis" in full_stream
    assert "Concurrent Hybrid Retrieval" not in full_stream

    # 3. Stream should finish cleanly without citations event
    assert '2:[{"type": "citations"' not in full_stream
    assert 'd:{"finishReason": "stop"' in full_stream
    assert '0:"Troubled ' in full_stream and '0:"(TARP)' in full_stream


@pytest.mark.anyio
async def test_stream_mixed_query_microsoft_and_inflation() -> None:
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
    mock_client.table().select().eq().order().execute.return_value = MagicMock(data=[])
    mock_client.table().insert().execute.side_effect = [
        MagicMock(data=[{"id": str(uuid.uuid4())}]),
        MagicMock(data=[{"id": str(uuid.uuid4())}]),
        MagicMock(data=[{"id": str(uuid.uuid4()), "chunk_id": str(chunk_id), "citation_index": 1}]),
    ]

    mock_retriever = MagicMock()
    mock_retriever.retrieve.return_value = [p]

    mock_agent = MagicMock()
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
        client=mock_client,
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

    # 2. Status message should show 4-Gate Grounding
    assert "4-Gate Fail-Closed Grounding Verification" in full_stream

    # 3. Verified citation for Microsoft should be streamed
    assert '2:[{"type": "citations"' in full_stream
    assert "MSFT" in full_stream
    assert 'd:{"finishReason": "stop"' in full_stream


@pytest.mark.anyio
async def test_stream_orchestrated_turn_yields_suggested_followups() -> None:
    """Verifies that suggested_followups in GroundedAnswer are yielded via SSE and stored in metadata."""
    thread_id = uuid.uuid4()
    mock_client = MagicMock()
    mock_client.table().select().eq().order().execute.return_value = MagicMock(data=[])
    mock_user_msg = {"id": str(uuid.uuid4())}
    mock_asst_msg = {"id": str(uuid.uuid4())}
    passage = _mock_passage(uuid.uuid4()).model_copy(
        update={
            "ticker": "MSFT",
            "company_name": "Microsoft Corporation",
            "citation_source": "Microsoft (MSFT) FY2024 10-K",
            "text": "Microsoft Cloud revenue grew 23% in fiscal year 2024.",
            "full_context_text": "Microsoft Cloud revenue grew 23% in fiscal year 2024.",
        }
    )
    mock_client.table().insert().execute.side_effect = [
        MagicMock(data=[mock_user_msg]),
        MagicMock(data=[mock_asst_msg]),
        MagicMock(data=[{"chunk_id": str(passage.chunk_id), "citation_index": 1}]),
    ]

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
        client=mock_client,
        thread_id=thread_id,
        user_content="What was Microsoft Cloud revenue in 2024?",
        retriever=mock_retriever,
        agent_override=mock_agent,
    ):
        chunks.append(s)

    full_stream = "".join(chunks)

    assistant = next(
        call.args[0]
        for call in mock_client.table().insert.call_args_list
        if call.args
        and isinstance(call.args[0], dict)
        and call.args[0].get("role") == "assistant"
    )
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
    monkeypatch, stream, valid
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
    save = MagicMock(return_value={"id": str(uuid.uuid4())})
    monkeypatch.setattr(orchestrator, "save_message", save)
    citations = MagicMock(side_effect=lambda client, message_id, rows: rows)
    monkeypatch.setattr(orchestrator, "save_citations", citations)
    retriever = MagicMock()
    retriever.retrieve.return_value = [passage]
    agent = MagicMock(run=AsyncMock(return_value=MagicMock(output=answer)))
    args = {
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
        assert citations.call_args.args[2][0]["snippet"] == snippet
        assert snippet in output
        assert "$88 billion" not in citations.call_args.args[2][0]["snippet"]
    else:
        assert not citations.called or not citations.call_args.args[2]
        assert "could not verify" in saved["content"].lower()
        assert "Grounding verified" not in output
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
    monkeypatch, stream, prompt, reply, refusal, allowed
):
    history = [{"role": "user", "content": "What were Apple's net sales?"}]
    monkeypatch.setattr(orchestrator, "list_messages", lambda **kwargs: history)
    save = MagicMock(return_value={"id": str(uuid.uuid4())})
    monkeypatch.setattr(orchestrator, "save_message", save)
    retriever = MagicMock()
    retriever.retrieve.return_value = []
    answer = GroundedAnswer(
        answer=reply,
        has_sufficient_evidence=not refusal,
        suggested_followups=[] if allowed else ["Rejected suggestion"],
    )
    args = {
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
            assert "Verified & Streaming" not in output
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
async def test_one_correction_before_saving_a_filing_answer(monkeypatch, corrected):
    from pydantic_ai.messages import ModelResponse, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    from app.assistant.agent import create_document_agent

    passage = _mock_passage(uuid.uuid4())
    attempts = []

    def respond(messages, info):
        attempts.append(len(messages))
        good = corrected and len(attempts) == 2
        payload = {
            "answer": "Apple reported iPhone sales of $201,183 million [^1].",
            "citations": [{
                "chunk_id": str(passage.chunk_id),
                "citation_label": "[^1]",
                "ticker": "AAPL",
                "fiscal_year": 2024,
                "snippet": passage.text if good else "invented quote",
            }],
        }
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, payload)])

    agent = create_document_agent(model=FunctionModel(respond))
    retriever = MagicMock()
    retriever.retrieve.return_value = [passage]
    save = MagicMock(return_value={"id": str(uuid.uuid4())})
    monkeypatch.setattr(orchestrator, "save_message", save)
    monkeypatch.setattr(orchestrator, "list_messages", lambda **kwargs: [])
    monkeypatch.setattr(orchestrator, "save_citations", lambda *args: args[2])
    result = await orchestrate_turn(
        client=MagicMock(), thread_id=uuid.uuid4(), user_content="Apple iPhone sales in 2024?",
        retriever=retriever, agent_override=agent,
    )
    assert len(attempts) == 2
    assert save.call_count == 2
    assert result.validation.is_valid == corrected
    assert ("201,183" in save.call_args.kwargs["content"]) == corrected


def test_year_only_followup_preserves_metrics_but_not_comparison_requests():
    prior = [{"role": "user", "content": "What were Apple iPhone and Services sales in fiscal 2024?"}]
    assert orchestrator._year_followup("What about 2023?", prior, "AAPL") == (
        "What were Apple iPhone and Services sales in fiscal 2023?"
    )
    assert orchestrator._year_followup("Compare with 2023?", prior, "AAPL") is None
    assert orchestrator._year_followup("What about 2023?", prior, "MSFT") is None
    prior[0]["content"] = "Compare Apple sales in 2022 and 2024."
    assert orchestrator._year_followup("What about 2023?", prior, "AAPL") is None
