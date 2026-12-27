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
    "operating income": r"operating (?:income|profit|loss)|(?:income|loss) from operations",
    "operating expenses": r"operating expenses?|opex",
    "capitalized research": r"capitalized research and development",
    "research credit": r"research and development credits?",
    "research expense": r"research (?:and|&) development|R\s*&\s*D",
    "pretax income": r"income before (?:income )?taxes|pre[- ]?tax income",
    "income tax": r"income tax (?:expense|provision)|provision for income taxes",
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


# Geographic disclosures label rows by billing location or sales region.
_REGION = re.compile(
    r"\b(?:united states(?: of america)?|U\.S\.?|USA|US|greater china|china|"
    r"taiwan|singapore|japan|germany|united kingdom|UK|canada|europe|americas|"
    r"rest of asia pacific|asia pacific|EMEA|APAC|other countries|other international)\b",
    re.IGNORECASE,
)


def _regions(text: str) -> set[str]:
    names = set()
    for match in _REGION.finditer(text):
        # Lowercase 'us' is usually a pronoun in filing prose.
        if match[0] == "us":
            continue
        name = match[0].lower().replace(".", "")
        if name in {"united states", "united states of america", "usa"}:
            name = "us"
        names.add(name)
    return names


def compatible_subjects(claim: str, source: str) -> bool:
    """Reject conflicting recognized subjects in prose with repeated values."""

    def subject(text: str) -> str | None:
        return _metric(text) or (
            "expenses" if re.search(r"\bexpenses?\b", text, re.IGNORECASE) else None
        )

    left, right = subject(claim), subject(source)
    categories = _categories(claim)
    return (not left or not right or left == right) and (
        not categories or not _categories(source) or categories == _categories(source)
    )


def matches_row(statement: str, label: str, heading: str = "") -> bool:
    regions = _regions(statement)
    row_regions = _regions(label)
    if (regions or row_regions) and regions != row_regions:
        return False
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
    measure = _metric(statement)
    row_measure = _metric(label)
    if not measure:
        return True
    if row_measure:
        return measure == row_measure
    # Only a total or a named segment can inherit a table measure. An
    # unrelated detail line must not borrow a neighboring row's label.
    if regions and measure == "revenue":
        # A location alone can inherit revenue only from its own sales section.
        return _metric(heading) == measure
    if categories or re.fullmatch(
        r"total(?:\s*\(\d+\))?", label.strip(), re.IGNORECASE
    ):
        return _metric(heading) == measure
    return False
