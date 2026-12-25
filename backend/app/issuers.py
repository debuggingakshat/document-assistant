"""Covered filing issuers shared by routing, ranking and grounding."""

import re

_ISSUERS = {
    "AAPL": re.compile(r"\b(?:apple|aapl)\b", re.IGNORECASE),
    # Product names alone also occur in unrelated support questions.
    "AMZN": re.compile(
        r"\b(?:amazon|amzn|aws(?:['’]s)?\s+(?:net sales|revenues?|operating income|margins?))\b",
        re.IGNORECASE,
    ),
    "GOOGL": re.compile(
        r"\b(?:alphabet|google|googl?|youtube(?:['’]s)?\s+(?:ads?|advertising)\s+revenues?)\b",
        re.IGNORECASE,
    ),
    "MSFT": re.compile(r"\b(?:microsoft|msft)\b", re.IGNORECASE),
    "NVDA": re.compile(r"\b(?:nvidia|nvda)\b", re.IGNORECASE),
}


COVERED_TICKERS = frozenset(_ISSUERS)


def covered_tickers(text: str) -> set[str]:
    return {ticker for ticker, pattern in _ISSUERS.items() if pattern.search(text)}
