"""Financial query expansion and GAAP line-item synonym mapping."""

import re

# Domain-specific mapping: ONLY expand true abbreviations and colloquial terms
FINANCIAL_ACRONYMS: dict[str, str] = {
    "capex": "property and equipment",
    "capital expenditure": "property and equipment",
    "capital expenditures": "property and equipment",
    "buyback": "repurchase of common stock",
    "buybacks": "repurchases of common stock",
    "rpo": "remaining performance obligations",
    "cogs": "cost of sales",
    "ebitda": "earnings before interest taxes depreciation and amortization",
    "ppe": "property and equipment",
    "advertising": "ads",
    "ad revenue": "advertising ads",
    "ad revenues": "advertising ads",
}


_TERM = re.compile(
    r'"[^"]*"|\b(?:' + "|".join(map(re.escape, FINANCIAL_ACRONYMS)) + r")\b",
    re.IGNORECASE,
)


def expand_financial_query(query: str) -> tuple[str, str]:
    """Keep literal wording searchable and leave user-quoted phrases intact."""
    clean = " ".join(query.split())
    additions: dict[str, None] = {}

    def expand(match: re.Match[str]) -> str:
        term = FINANCIAL_ACRONYMS.get(match[0].lower())
        if not term:
            return match[0]
        additions[term] = None
        return f'"{term}"'

    expanded = _TERM.sub(expand, clean)
    if not additions:
        return clean, clean
    return " ".join([clean, *additions]), f"{clean} OR {expanded}"
