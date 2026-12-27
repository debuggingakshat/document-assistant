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


def asks_for_full_group(question: str) -> bool:
    if re.search(
        r"\b(?:all|the) (?:five|5) (?:covered )?(?:companies|issuers)\b",
        question,
        re.IGNORECASE,
    ):
        return True
    # A named subset takes precedence over an unqualified "each company".
    return not covered_tickers(question) and bool(
        re.search(
            r"^\s*for each (?:covered )?(?:company|issuer),", question, re.IGNORECASE
        )
    )


# A lowercase continuation can qualify the quote or supply the reporting verb.
_AFTER_SUFFIX = r"(?i:(?<=\binc\.)|(?<=\bcorp\.))"
_EMPHASIS = r"(?:\*{1,2}|_{1,2})"
_CONTINUATION = rf"{_EMPHASIS}?(?:[a-z]|(?i:and)\b)"
_SUFFIX_CONTINUATION = rf"(?!{_AFTER_SUFFIX}[ \t]+{_CONTINUATION})"
# Filing prose contains both HTML entities and currency abbreviations.
_PROSE_CONTINUATION = _SUFFIX_CONTINUATION + r"(?!(?<=\bU\.S\.)[ \t]+(?:dollars?|and)\b)"
CLAIM_BREAK = r"(?<=[.!?;])(?<!&amp;)" + _PROSE_CONTINUATION + r"(?![ \t]+\[\^)[ \t]+"
QUOTE_BREAK = r"(?<=[.!?])" + _PROSE_CONTINUATION + r"\s+|\n+"

_SUFFIX_WRAP = re.compile(
    rf"{_AFTER_SUFFIX}({_EMPHASIS})?[ \t]*\r?\n[ \t]*(?={_CONTINUATION})"
)


def claim_text(text: str) -> str:
    """Expose word boundaries in emphasized claims without changing identifiers."""
    return re.sub(r"(?<!\w)(_{1,2})([^\s_][^_\n]*?)\1(?!\w)", r"\2", text.replace("**", ""))


def join_suffix_wraps(text: str) -> str:
    """Join a single wrapped continuation, preserving paragraph boundaries."""
    return _SUFFIX_WRAP.sub(r"\1 ", text)


_PARTNER_NAME = (
    r"(\w+)\b(?:,?\s+(?:corporation|incorporated|llc|(?:corp|inc)\b(?:\.(?=,|\s+and\b))?)(?!\w))?"
)
_COUNTERPARTY = re.compile(
    r"\b(?:(?:partnerships?|agreements?|contracts?)\s+with|purchases?\s+from)\s+" + _PARTNER_NAME,
    re.IGNORECASE,
)
_NEXT_PARTNER = re.compile(
    r"(?:,\s*(?:and\s+)?|\s+and\s+)" + _PARTNER_NAME
    + r"(?=\s*(?:[,.;:—–]|\[\^|and\b|$))",
    re.IGNORECASE,
)


def _partner_list_end(text: str, start: int) -> int:
    while item := _NEXT_PARTNER.match(text, start):
        if not covered_tickers(item[1]):
            break
        start = item.end()
    return start


def terminal_partner_reporter(text: str) -> str | None:
    """Allow a sole filing only for an unambiguous trailing partner list."""
    partner = _COUNTERPARTY.search(text)
    if not partner or not covered_tickers(partner[1]):
        return None
    end = _partner_list_end(text, partner.end())
    if text[end:].strip().removesuffix(".").strip():
        return None
    reporters = covered_tickers(text[:partner.start()])
    return next(iter(reporters)) if len(reporters) == 1 else None


def reporting_issuers(text: str) -> set[str]:
    parts = []
    start = 0
    for partner in _COUNTERPARTY.finditer(text):
        parts.append(text[start:partner.start()])
        start = _partner_list_end(text, partner.end())
    parts.append(text[start:])
    return covered_tickers(" ".join(parts))


_LICENSING = re.compile(
    r"^(?:for example, )?(?:the company earns|we earn) revenue from licensing "
    r"arrangements with " + _PARTNER_NAME
    + r'(?:\s*\("\1"\))?(?P<tail>(?: and other companies)?'
    r"(?: to [^,.;]+)?(?:, and (?:certain of )?these arrangements are [^.;]+)?)[.]?$",
    re.IGNORECASE,
)


def licensing_counterparty(text: str) -> bool:
    """Only the licensee is named in this first-person disclosure."""
    match = _LICENSING.fullmatch(text.strip())
    if not match or not covered_tickers(match[1]):
        return False
    return not covered_tickers(match["tail"])
