"""Recognized filing row labels shared by coverage and figure checks."""

import re

BREAKDOWNS = {
    "AAPL": {
        "iPhone": "iPhone",
        "Services": "Services",
        "Mac": "Macs?",
        "iPad": "iPads?",
        "Wearables": "Wearables",
    },
    "AMZN": {
        "AWS": "AWS|Amazon Web Services",
        "North America": "North America",
        "International": "International",
    },
    "GOOGL": {
        "Google Search": "Google Search",
        "YouTube ads": "YouTube (?:ads|advertising)",
        "Google Network": "Google Network",
        "subscriptions, platforms and devices": r"subscriptions[\s,/]+platforms[\s,/]+(?:and )?devices",
        "Google Cloud": "Google Cloud",
    },
}


_CATEGORIES = {
    name: re.compile(rf"\b(?:{aliases})\b", re.IGNORECASE)
    for labels in BREAKDOWNS.values()
    for name, aliases in labels.items()
}
_METRICS = {
    "cost of revenue": r"costs? of (?:net )?(?:revenues?|sales)",
    "revenue": r"revenues?|sales",
    "operating income": r"operating (?:income|profit|loss)",
    "net income": r"net (?:income|profit|loss)",
    "gross profit": r"gross profit",
    "operating margin": r"operating margins?",
    "gross margin": r"gross margins?",
}


def _categories(text: str) -> set[str]:
    names = {name for name, pattern in _CATEGORIES.items() if pattern.search(text)}
    if "AWS" in names:
        names.discard("Services")
    return names


def _metric(text: str) -> str | None:
    for name, aliases in _METRICS.items():
        if re.search(rf"\b(?:{aliases})\b", text, re.IGNORECASE):
            return name
    return None


def matches_row(statement: str, label: str) -> bool:
    categories = _categories(statement)
    row_categories = _categories(label)
    if categories and categories != row_categories:
        return False
    if (
        row_categories
        and not categories
        and re.search(r"\btotal\b", statement, re.IGNORECASE)
    ):
        return False
    # Segment rows often inherit their measure from a separate table heading.
    measure = _metric(statement)
    row_measure = _metric(label)
    return not measure or not row_measure or measure == row_measure
