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


_RESEARCH = re.compile(
    r"\b(?:r\s*&\s*d|research (?:and|&) development)\b", re.IGNORECASE
)


def research_staffing(query: str) -> bool:
    """Keep department counts distinct from research spending and literal searches."""
    return (
        '"' not in query
        and " OR " not in query
        and bool(_RESEARCH.search(query))
        and bool(
            re.search(
                r"\b(?:headcount|staff(?:ing)?|employees|personnel|people|workers)\b",
                query,
                re.IGNORECASE,
            )
        )
        and not re.search(
            r"\b(?:expenses?|costs?|spend(?:ing)?|spent|per employee)\b",
            query,
            re.IGNORECASE,
        )
    )


def expand_financial_query(query: str) -> tuple[str, str]:
    """Keep literal wording searchable and leave user-quoted phrases intact."""
    clean = " ".join(query.split())
    if research_staffing(clean):
        # Single-letter tokens in R&D disappear during keyword extraction.
        return f"{clean} research and development employees", clean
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


# Keep the full question for the embedding. Short filing labels avoid requiring
# issuer names and narrative terms inside the same row as the measure.
_LABELS = {
    "capital expenditures": (
        "additions to property and equipment",
        "purchases of property and equipment",
        "net cash used in investing activities",
    ),
    "additions to property and equipment": ("additions to property and equipment",),
    "compute revenue": ("compute", "revenue by end market"),
    "networking revenue": ("networking", "revenue by end market"),
    "automotive revenue": ("automotive", "revenue by end market"),
    "advertising services": ("advertising services", "consolidated net sales"),
    "headcount": ("employees", "full-time", "employed"),
    "inventory levels": ("inventories", "current assets"),
    r"fulfillment(?=\b.*\b(?:costs?|expenses?|spending)\b)": (
        "fulfillment",
        "operating expenses",
        "cost of sales",
    ),
    "aws net sales": ("AWS", "AWS sales"),
    "office 365 commercial": ("Office 365 Commercial", "seat growth"),
    r"(?:direct )?customer [a-z]": ("direct customer", "customer concentration"),
}


def sales_contributor(query: str) -> str | None:
    """Identify a product or segment asked about as a share of sales."""
    match = re.search(
        r"\b(?:did|does|do) ([\w-]+(?: [\w-]+){0,3}) contribute to (?:[\w'-]+ ){0,4}(?:sales|revenues?)\b",
        query,
        re.IGNORECASE,
    )
    return match[1] if match else None


def geographic_sales(query: str) -> bool:
    return bool(re.search(r"\bgeographic(?:al)? (?:net )?(?:revenues?|sales)\b", query, re.IGNORECASE))


def filing_keywords(query: str, expanded: str) -> str:
    if '"' in query or "purchases of property" in query.lower() or " OR " in query:
        return expanded
    if re.search(r"\brisk[- ]factors?\b", query, re.IGNORECASE):
        return f'{expanded} OR "adversely affect" OR "material adverse"'
    if geographic_sales(query):
        return 'revenue "United States" OR "net sales" "United States" OR "geographic areas"'
    if research_staffing(query):
        return " OR ".join(
            f'{term} "research and development"'
            for term in ("employees", "personnel", "staff")
        )
    contributor = sales_contributor(query)
    if contributor:
        return f'"{contributor} revenue" OR "{contributor} sales"'
    labels = [
        label
        for name, aliases in _LABELS.items()
        if re.search(rf"\b{name}\b", query, re.IGNORECASE)
        for label in aliases
    ]
    # Do not replace a named segment's separate income and margin measures.
    if (
        not labels
        and "operating margin" in query.lower()
        and "operating income" not in query.lower()
    ):
        labels.extend(("operating income", "operating margins"))
    if (
        re.search(r"\bAWS\b", query, re.IGNORECASE)
        and "cloud" in query.lower()
        and "growth" in query.lower()
    ):
        labels.extend(("AWS sales increased", "cloud revenues increased"))
    return (
        " OR ".join(f'"{term}"' for term in dict.fromkeys(labels))
        if labels
        else expanded
    )
