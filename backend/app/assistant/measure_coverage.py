"""Evidence requirements for explicit single-issuer filing questions."""

import re
from collections.abc import Iterable, Iterator
from uuid import UUID

from app.assistant.schemas import CitationItem

_RATE = r"\d[\d,.]*\s*(?:%|percent\b|percentage points?|basis points?|bps\b)"
_VALUE = r"[$€£]\s*\d|\b\d[\d,.]*\s*(?:thousand|million|billion|trillion|[mb]n?)\b|\b\d{1,3}(?:,\d{3})+\b"
_DRIVER = r"\b(?:driven by|due to|because|reflects?|result(?:s|ed)? from|attributable to|led by|contributed to|boosted by|primary drivers?|drove|on account of|as a result of|stemming from|primarily from)\b"
_SALES = r"\b(?:revenues?|sales)\b"
_INCOME = r"\b(?:operating (?:income|loss|profit)|income from operations)\b"
PERIOD = re.compile(r"(?<![\w$.,^])(?:FY\s*)?(20\d{2})\b(?!,\d{3})", re.IGNORECASE)

# A named line item can stand alone in a table without a repeated "revenue" heading.
_ITEMS = {
    "Intelligent Cloud": r"intelligent cloud",
    "YouTube ads": r"youtube (?:ads|advertising)",
    "advertising services": r"advertising services",
    "free cash flow": r"free cash flow|\bFCF\b",
    "Greater China": r"greater china",
    "Wearables": r"wearables",
    "Automotive": r"automotive",
    "subscriptions": r"subscriptions,? platforms",
    "fulfillment": r"fulfilment|fulfillment",
    "shipping": r"shipping",
    "severance": r"severance",
    "repurchases": r"repurchas\w*|buybacks?",
    "dividends": r"dividends?",
    "inventory": r"inventories|inventory (?:levels?|balance)|\binventory\b(?! purchase)",
    "purchase obligations": r"purchase (?:obligations?|commitments?)|supply and capacity obligations",
    "property and equipment": r"(?:additions to|purchases of) property and equipment",
    "research and development": r"research (?:and|&) development|R\s*&\s*D",
}


def _matches(text: str, *patterns: str) -> bool:
    return all(re.search(pattern, text, re.IGNORECASE) for pattern in patterns)


def _amounts(question: str) -> Iterator[tuple[str, str]]:
    for label, pattern in _ITEMS.items():
        if _matches(question, pattern):
            yield label, pattern
    if _matches(question, _INCOME):
        yield "operating income or loss", _INCOME
    if _matches(question, r"net income"):
        yield "net income", r"net (?:income|profit|loss)"
        if _matches(question, "gross margin"):
            yield "gross margin", r"gross (?:margin|profit)"
    if _matches(question, _SALES) and _matches(question, _INCOME + "|net income"):
        yield "sales", _SALES
    for category in ("Compute", "Networking"):
        if _matches(question, rf"\b{category} revenues?\b"):
            yield category, rf"\b{category}\b"


def _details(q: str) -> Iterator[tuple[str, tuple[str, ...]]]:
    if _matches(q, r"\b(?:drove|growth drivers?|driving|and why)\b"):
        topics = []
        for group in (
            ("products", "services"),
            ("Office 365", "Productivity and Business Processes"),
        ):
            if all(_matches(q, topic) for topic in group):
                topics.extend(group)
        for topic in topics or [""]:
            yield f"{topic} drivers".strip(), (topic, _DRIVER)
    if _matches(q, "growth rate"):
        topic = "Azure" if _matches(q, "Azure") else ""
        yield f"{topic} growth rate".strip(), (topic, _RATE)
    if _matches(q, "recognition schedule"):
        if _matches(q, "commercial"):
            yield "commercial obligations", ("commercial", _VALUE)
        yield (
            "recognition timing",
            (r"recogni[sz]\w*", r"months?|years?|thereafter", _RATE + "|" + _VALUE),
        )
    if _matches(q, "calculat", "free cash flow"):
        yield (
            "calculation",
            (
                r"operations|operating (?:activities|cash)",
                r"less|minus|reduced by|subtract| - ",
            ),
        )
    if _matches(q, "gross margin", "expand|expansion", "how much"):
        yield (
            "gross margin change",
            ("gross margin", _RATE, r"expand|increas|grew|higher|rose|points?|bps"),
        )
    if _matches(q, "acquisition", "impact|effect"):
        yield (
            "acquisition impact",
            (
                "acquisition|Activision",
                r"contribut|increas|decreas|growth|points? of .*impact|boost|reduc",
            ),
        )
    if _matches(q, "foreign currenc|exchange rate", "headwind|tailwind", _SALES):
        yield (
            "currency impact",
            (
                r"currenc|exchange rate",
                r"sales|revenue",
                r"unfavorable|favorable|headwind|tailwind|adverse|negative|positive|reduced|hurt",
            ),
        )
    if _matches(q, "dividend", "per share", r"\bpay\b|paid"):
        for label, pattern in (
            ("declaration", "declar"),
            ("payment", r"\bpaid\b|payment"),
        ):
            yield label, (pattern, _VALUE, r"per (?:common )?share")


def _measures(question: str) -> Iterator[tuple[str, tuple[str, ...]]]:
    # Descriptive filing comparisons use the topic and trend checks instead.
    numeric = _matches(
        question, r"\b(?:what (?:was|were|is|are)|how much|breakdown|amount of)\b"
    )
    if numeric:
        segments = [
            s
            for s in (
                "AWS|Amazon Web Services",
                "International",
                "Google Cloud",
                "Google Services",
            )
            if _matches(question, rf"\b(?:{s})\b")
        ]
        # One segment scopes all requested operating measures. Multiple segments
        # are handled separately by the category comparison validator.
        scope = segments[0] if len(segments) == 1 else ""
        for name, pattern in _amounts(question):
            if pattern in (_SALES, _INCOME):
                yield name, (scope, pattern, _VALUE)
            else:
                yield name, (pattern, _VALUE)
        if _matches(question, _INCOME, "margin"):
            yield "margin", (scope, "margin", _RATE)
    if _matches(question, "percentage"):
        topic = ""
        if _matches(question, r"TAC|traffic acquisition"):
            topic = r"TAC|traffic acquisition"
        elif _matches(question, _ITEMS["research and development"]):
            topic = _ITEMS["research and development"]
        yield "percentage", (topic, _RATE)
    if _matches(question, r"\d+\s*%"):
        for customer in re.findall(r"\bcustomer [a-z]\b", question, re.IGNORECASE):
            yield (
                customer,
                (
                    rf"{customer}(?![a-z])",
                    _RATE + r"|(?:below|under|less than|at most) (?:the )?threshold",
                ),
            )


def measure_gaps(
    question: str, pairs: Iterable[tuple[str, CitationItem]], ambiguous: set[UUID]
) -> list[str]:
    pairs = list(pairs)
    gaps = []
    years = set(PERIOD.findall(question))
    if len(years) == 2 and _matches(question, r"annual|each year"):
        start, end = sorted(map(int, years))
        if end - start <= 10 and _matches(question, r"\b(?:to|through)\b|[–—-]"):
            years = {str(y) for y in range(start, end + 1)}
    for name, patterns in _measures(question):
        supported = set()
        for claim, source in pairs:
            if _matches(claim, *patterns) and _matches(source.snippet, *patterns):
                cited = set(PERIOD.findall(source.snippet))
                if not cited and source.chunk_id not in ambiguous:
                    cited = {str(source.fiscal_year)}
                stated = set(PERIOD.findall(claim))
                # An unlabeled claim cannot fill several requested periods from
                # a multi-year excerpt. A single explicit source year is unambiguous.
                if not stated and len(cited) == 1:
                    stated = cited
                supported.update(cited & stated)
        if not supported:
            gaps.append(name)
        elif years:
            gaps.extend(f"{name} FY{year}" for year in sorted(years - supported))
    for name, patterns in _details(question):
        if not any(
            _matches(claim, *patterns) and _matches(source.snippet, *patterns)
            for claim, source in pairs
        ):
            gaps.append(name)
    return gaps
