import pytest

from app.chat.orchestrator import plan_retrieval


def user(content):
    return {"role": "user", "content": content}


@pytest.mark.parametrize(
    ("period", "year"),
    [
        ("FY2024", 2024),
        ("fy24", 2024),
        ("FY 24 and 2024", 2024),
        ("2024 and fiscal 2024", 2024),
        ("FY21–FY25", None),
        ("2021-25", None),
        ("FY2024 through FY2026", None),
        ("2023 and 2024", None),
        ("FY26", 2026),
        ("2019", 2019),
        ("latest 10-K", 2025),
    ],
)
def test_period(period, year):
    assert plan_retrieval(f"Apple sales {period}", []).fiscal_year == year


def test_repeat_and_change_period():
    prior = [user("Apple Services revenue FY24?"), user("FY23?")]
    route = plan_retrieval("FY2022?", prior)
    assert (route.ticker, route.fiscal_year) == ("AAPL", 2022)
    assert route.followup == "Apple Services revenue FY2022?"
    prior.append(user("How about their operating income?"))
    route = plan_retrieval("And FY22?", prior)
    assert "operating income" in route.query
    assert "Services" not in route.query


def test_user_controls_issuer():
    prior = [
        user("Apple sales FY24"),
        user("GOOG sales FY23"),
        {"role": "assistant", "content": "Apple also reported sales."},
    ]
    route = plan_retrieval("What was its operating income?", prior)
    assert (route.ticker, route.fiscal_year) == ("GOOGL", 2023)
    assert plan_retrieval("MSFT sales?", prior).fiscal_year is None
    assert plan_retrieval("What about inflation?", prior).intent == "general_finance"


@pytest.mark.parametrize(
    "boundary",
    [
        "Compare Apple and Amazon revenue",
        "What is EBITDA?",
        "Tesla sales?",
        "Should I buy Apple?",
        "What about inflation?",
    ],
)
def test_stop_at_topic_change(boundary):
    prior = [user("Apple sales FY24"), user(boundary)]
    assert plan_retrieval("What about its revenue?", prior).ticker is None


def test_prompt_context_stays_with_active_issuer():
    from app.chat.orchestrator import _conversation_history

    prior = [
        user("Apple sales FY24"),
        user("GOOG sales FY23"),
        {"role": "assistant", "content": "Apple also reported sales."},
    ]
    route = plan_retrieval("And its margins?", prior)
    assert _conversation_history(route, prior) == "[User]: GOOG sales FY23"
    for question in ("MSFT sales?", "What is inflation?", "Define EBITDA"):
        assert not _conversation_history(plan_retrieval(question, prior), prior)
