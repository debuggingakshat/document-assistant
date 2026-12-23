"""Exercise the actual starter cards through the same planner as chat."""

import json
import re
from pathlib import Path

import pytest

from app.chat.orchestrator import plan_retrieval

_CHAT = (
    Path(__file__).resolve().parents[3] / "frontend/src/components/chat/ChatArea.tsx"
)


def test_starter_routes():
    cards = (
        _CHAT.read_text()
        .split("const ALL_STARTER_PROMPTS = [", 1)[1]
        .split("\n]", 1)[0]
    )
    questions = [
        json.loads(q)
        for q in re.findall(r'^\s*question: (".*"),$', cards, re.MULTILINE)
    ]
    assert len(questions) == 36
    assert [
        q for q in questions if plan_retrieval(q, []).intent != "sec_filing_rag"
    ] == []


@pytest.mark.parametrize(
    ("question", "intent", "ticker"),
    [
        ("YouTube ad revenue?", "sec_filing_rag", "GOOGL"),
        ("AWS net sales?", "sec_filing_rag", "AMZN"),
        ("How do I skip YouTube ads?", "out_of_domain_refusal", None),
        ("How do I deploy to AWS?", "out_of_domain_refusal", None),
        ("What is EBITDA?", "general_finance", None),
        ("Net sales?", "sec_filing_rag", None),
        ("Compare Apple and Tesla net sales", "sec_filing_rag", "AAPL"),
        ("Compare Apple and YouTube advertising revenues", "sec_filing_rag", None),
        ("Tesla net sales?", "unindexed_issuer_refusal", None),
        ("Should I buy Apple based on net sales?", "trading_advice_refusal", None),
    ],
)
def test_mixed_and_ambiguous_routes(question, intent, ticker):
    route = plan_retrieval(question, [])
    assert (route.intent, route.ticker) == (intent, ticker)
