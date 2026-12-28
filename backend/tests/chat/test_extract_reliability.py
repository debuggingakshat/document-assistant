"""Independent examples for extract completion and coverage."""

from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.assistant.agent import DocumentAgentDeps, _resolve_draft
from app.assistant.schemas import AnswerDraft, Claim, DraftCitation
from app.chat.orchestrator import _prepare_answer
from app.grounding.validator import GroundingValidator
from app.retrieval.models import RetrievedPassage


def _replay(rows, question="Apple results in FY2024"):
    passages, claims, citations = [], [], []
    for i, (ticker, text, claim, snippet) in enumerate(rows, 1):
        passage = RetrievedPassage(
            chunk_id=uuid4(),
            document_id=uuid4(),
            ticker=ticker,
            company_name=ticker,
            fiscal_year=2024,
            filing_type="10-K",
            filing_date="",
            chunk_index=i,
            text=text,
            full_context_text=text,
            is_table=text.startswith("|"),
            rrf_score=1,
        )
        passages.append(passage)
        claims.append(Claim(text=claim, citation_ids=[i]))
        citations.append(
            DraftCitation(
                citation_id=i,
                chunk_id=passage.chunk_id,
                ticker=ticker,
                fiscal_year=2024,
                snippet=snippet,
            )
        )
    deps = DocumentAgentDeps(
        retriever=Mock(), initial_passages=passages, question=question
    )
    draft = _resolve_draft(AnswerDraft(answer=claims, citations=citations), deps)
    published, validation, _ = _prepare_answer(
        draft, GroundingValidator(), deps, True, "offline", None
    )
    return published, validation


def test_restore_qualifier_in_visible_claim_and_citation():
    claim = "Growth was driven by higher volumes"
    sentence = claim + ", partly offset by lower prices."
    result, check = _replay([("AAPL", sentence, claim, claim)])
    assert check.is_valid
    assert "partly offset by lower prices" in result.answer
    assert result.citations[0].snippet == sentence


@pytest.mark.parametrize("prefix", ["It is incorrect that ", "The filing denies that "])
def test_cannot_restore_cause_from_middle_of_denial(prefix):
    claim = "Growth was driven by higher volumes"
    _, check = _replay([("AAPL", prefix + claim + " in Europe.", claim, claim)])
    assert not check.is_valid


def test_copied_row_keeps_scale_and_section():
    row = "Hardware | $480 | $460"
    table = "| (In millions) | 2024 | 2023 |\n| Sales | | |\n| " + row + " |"
    result, check = _replay([("AAPL", table, row, row)])
    assert check.is_valid
    assert result.citations[0].snippet == table


@pytest.mark.parametrize(
    "header,claim",
    [
        ("2024 (forecast)", "| Hardware | $480 | $460 |"),
        ("2024", "| Hardware | $460 | $480 |"),
        ("2024", "| Hardware | $48 | $460 |"),
    ],
)
def test_row_repair_cannot_hide_forecast_or_change_cells(header, claim):
    table = f"| (In millions) | {header} | 2023 |\n| Hardware | $480 | $460 |"
    _, check = _replay([("AAPL", table, claim, table)])
    assert not check.is_valid


@pytest.mark.parametrize("snippet", ["@1", "Repurchases were $9 million."])
def test_undated_claim_cannot_borrow_filing_year(snippet):
    text = "Repurchases were $9 million. The comparison covers 2023 and 2024."
    result, check = _replay(
        [("AAPL", text, "Repurchases were $9 million.", snippet)],
        "How much did Apple spend on repurchases in 2024?",
    )
    assert check.is_valid
    assert not result.has_sufficient_evidence


@pytest.mark.parametrize(
    "sales,complete",
    [
        ("AWS sales increased by $3 billion.", False),
        ("AWS sales increased 12% to $28 billion.", True),
        ("AWS sales were $28 billion.", False),
    ],
)
def test_each_business_needs_both_level_and_change(sales, complete):
    question = "Compare Amazon AWS and Microsoft Cloud revenue and growth in 2024."
    cloud = "Microsoft Cloud revenue grew 13% to $35 billion."
    result, check = _replay(
        [("AMZN", sales, sales, sales), ("MSFT", cloud, cloud, cloud)], question
    )
    assert check.is_valid
    assert result.has_sufficient_evidence is complete


@pytest.mark.parametrize("join", [" ", "\n"])
def test_dated_extract_preserves_column_order_and_history(join):
    from app.database.chats import visible_message

    row = "| Licensing | (3,200) | 5,400 |"
    table = join.join(
        [
            "| In millions | 2023 | 2024 |",
            "|---|---|---|",
            "| **Operating income** | | |",
            row,
        ]
    )
    result, validation = _replay([("AAPL", table, row, row)])
    assert validation.is_valid
    assert (
        result.answer
        == "In millions · Operating income · Licensing — 2023: (3,200) · 2024: 5,400 [^1]"
    )
    assert result.citations[0].snippet == table
    message = {
        "role": "assistant",
        "content": result.answer,
        "citations": [{"citation_index": 1, "snippet": table}],
    }
    assert not visible_message(message)["citations"][0].get("incomplete_excerpt")
    for altered in ("2023: 5,400 · 2024: (3,200)", "2023: 3,200 · 2024: 5,400"):
        _, validation = _replay(
            [
                (
                    "AAPL",
                    table,
                    "In millions · Operating income · Licensing — " + altered,
                    table,
                )
            ]
        )
        assert not validation.is_valid


@pytest.mark.parametrize(
    "header", ["2023 | 2023", "2023 | 2024E", "2023 | Forecast", "2023 | 2024 | 2025"]
)
def test_no_automatic_assignment_for_ambiguous_columns(header):
    from app.grounding.dated_rows import dated_rows

    assert dated_rows(f"| Sales | {header} | |---|---|---| | Books | 40 | 50 |") == {}


def test_duplicate_cells_across_sections_are_not_resolved():
    from app.grounding.dated_rows import dated_rows

    row = "| Books | 40 | 50 |"
    assert not dated_rows(
        f"| Sales | 2023 | 2024 | |---|---|---| {row} | Expenses | | | {row}"
    )


def test_recover_whole_sentence_including_fiscal_period_and_offset():
    fragment = "Sales rose 15%"
    text = fragment + " in fiscal year 2024, partially offset by returns."
    result, validation = _replay([("AAPL", text, fragment, fragment)])
    assert validation.is_valid
    assert result.citations[0].snippet == text
    assert "fiscal year 2024, partially offset by returns" in result.answer


@pytest.mark.parametrize("amount", ["(40", "40)", "4,0", "$$40"])
def test_malformed_amounts_do_not_gain_period_labels(amount):
    from app.grounding.dated_rows import dated_rows

    assert not dated_rows(
        f"| Sales | 2023 | 2024 | |---|---|---| | Books | {amount} | 50 |"
    )


@pytest.mark.parametrize("position", [0, 2])
def test_dash_percentage_cannot_replace_dated_value(position):
    from app.grounding.dated_rows import dated_rows

    cells = ["42", "5%", "40"]
    cells[position] = "-%"
    table = "| Sales | 2024 | Change | 2023 | |---|---|---|---| | Books | " + " | ".join(cells) + " |"
    assert not dated_rows(table)


@pytest.mark.parametrize(
    "claim,valid",
    [
        ("iPhone accounted for 50.4% of total net sales in 2024.", True),
        ("iPhone accounted for 50.3% of total net sales in 2024.", False),
        ("iPhone accounted for 50.4% of total net sales in 2023.", False),
        ("Services accounted for 50.4% of total net sales in 2024.", False),
        ("iPhone net sales were $504 in 2024.", True),
        ("iPhone net sales were $505 in 2024.", False),
    ],
)
def test_reconciled_sales_column(claim, valid):
    table = """| Description | 2024 | Change | 2023 |
|---|---|---|---|
| iPhone | $504 | 1% | $500 |
| Mac | 100 | 0% | 100 |
| iPad | 100 | 0% | 100 |
| Wearables, Home and Accessories | 96 | -% | 100 |
| Services (1) | 200 | 0% | 200 |
| Total net sales | $1,000 | 0% | $1,000 |"""
    _, result = _replay([("AAPL", table, claim, table)])
    assert result.is_valid is valid
    footnotes = table.replace("Accessories |", "Accessories (1)(2) |")
    _, annotated = _replay([("AAPL", footnotes, claim, footnotes)])
    assert annotated.is_valid is valid
    broken = table.replace("96 |", "95 |")
    _, result = _replay([("AAPL", broken, claim, broken)])
    assert not result.is_valid
    duplicate = table + "\n| iPhone | $504 | 1% | $500 |"
    _, result = _replay([("AAPL", duplicate, claim, duplicate)])
    assert not result.is_valid


def test_causal_connector_restores_only_exact_complete_quote():
    text = "Microsoft Cloud margin fell to 69% driven by the impact of scaling infrastructure, offset by savings."
    claim = text.replace("driven by the impact of", "due to")
    answer, result = _replay([("MSFT", text, claim, text)], "Microsoft Cloud margins")
    assert result.is_valid and text[:-1] in answer.answer
    for unsafe in (
        claim.split(",")[0] + ".",
        claim.replace("fell", "rose"),
        claim.replace("scaling infrastructure", "AI"),
    ):
        _, result = _replay([("MSFT", text, unsafe, text)], "Microsoft Cloud margins")
        assert not result.is_valid
