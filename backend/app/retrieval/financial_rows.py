"""Recognize a requested financial row in its table and fiscal context."""

import re
from collections.abc import Iterator

from app.issuers import covered_tickers
from app.periods import fiscal_filter
from app.retrieval.models import RetrievedChunk

CELL = re.compile(r"^([a-z][^=]{0,95}?), (?:[a-z]+ \d{1,2},\s*)?(20\d\d) = (.*)$")
NUMBER = re.compile(r"\(?\$?\s*\d[\d,]*(?:\.\d+)?%?\)?")
SALES = re.compile(r"\b(?:revenues?|sales)\b")
SCOPE = re.compile(
    r"stock[- ]based compensation|share[- ]based compensation|long[- ]lived assets|operating lease obligations|percent(?:age)? of (?:net )?(?:sales|revenues?)"
)
OPERATING = r"\b(?:operating (?:results?|profits?|income|loss(?:es)?)|income from operations|profitable|profitability)\b"
CHANGE = r"\b(?:grow|grew|growth|change[ds]?|expansion|expanded|increas\w*|decreas\w*|declin\w*|fell|fall|rose|rise)\b"
RATIO = r"\b(?:percent(?:age)?|rate|basis points|fraction|share of)\b|%"
EXPENSE = r"\b(?:expenses?|costs?|spending)\b"
COMP = r"\b(?:stock|share|equity)[- ]based compensation\b"
FLOW = r"\b(?:cash flows?|cash (?:used|provided|generated)|(?:operating|investing|financing) activities|proceeds|repayments?|purchases? of|additions to|payments? for|capex|capital expenditures?)\b"
BALANCE = r"\b(?:liabilit(?:y|ies)|assets?|inventories|inventory|goodwill|receivables?|payables?|debt|equity|borrowings?|commercial paper|retained earnings|investments?)\b"
EXCLUSION = re.compile(
    r"\b(?:excluding|except|without|separate from|rather than|instead of)\b"
)
GENERIC = {
    "total",
    "net",
    "gross",
    "income",
    "operating",
    "loss",
    "revenue",
    "revenues",
    "sales",
    "profit",
    "expense",
    "expenses",
    "cost",
    "costs",
    "other",
    "and",
    "of",
    "for",
    "the",
    "from",
    "in",
    "cash",
    "services",
    "products",
}


def words(text: str) -> str:
    text = re.sub(r"\bliabilities\b", "liability", text)
    return " ".join(re.findall("[a-z0-9]+", text))


def _cells(text: str, year: int) -> Iterator[tuple[re.Match[str], str]]:
    """Keep the active heading across other fiscal columns and unit annotations."""
    context = ""
    for part in re.split(r"\.\s+|\n+", text):
        part = part.strip().removesuffix(".")
        m = CELL.fullmatch(part)
        if not m:
            if not part.startswith(("(", "$")):
                context = part[-220:]
            continue
        label, period, value = m.groups()
        if int(period) != year:
            continue
        if not value or value.startswith("(in "):
            context = label
            continue
        yield m, context


def _matching_cell(q: str, text: str, year: int) -> re.Match[str] | None:
    if re.search(
        r"\b(?:growth|grow|grew|why|drivers?|drove|breakdown|risk|policy|impact)\b", q
    ):
        return None
    q = EXCLUSION.split(q, maxsplit=1)[0]
    requested = " " + words(q) + " "
    operating = re.search(r"\boperating (?:profit|income|loss)", q)
    sales = bool(SALES.search(q)) and not re.search(
        r"\b(?:cost of|operating (?:profit|income|loss))\b", q
    )
    for cell, context in _cells(text, year):
        label, _, value = cell.groups()
        if not NUMBER.fullmatch(value) or label + ",  =" in text:
            continue
        if any(words(s) not in requested for s in SCOPE.findall(context)):
            continue
        name = words(re.sub(r" \([a-z0-9]\)$", "", label))
        if not name or " " + name + " " not in requested:
            continue
        if "%" in value and not re.search(r"rate|percent|margin|%", q):
            continue
        tokens = set(name.split())
        if operating:
            if not re.search(r"\boperating (?:profit|income|loss)", context):
                continue
            if tokens - GENERIC and "%" not in value:
                return cell
            continue
        if sales and tokens - GENERIC and SALES.search(context) and "%" not in value:
            return cell
        if len(tokens) >= 2 and (tokens - GENERIC or name.startswith("total ")):
            if sales and not SALES.search(name) and not SALES.search(context):
                continue
            if re.search(
                r"\b(?:net|total|gross) " + re.escape(name) + r"\b", requested
            ):
                continue
            return cell
    return None


def _intent(q: str) -> str | None:
    if re.search(
        r"\b(?:why|risk\w*|drivers?|drove|policy|policies|explain|breakdown)\b", q
    ):
        return None
    q = EXCLUSION.split(q, maxsplit=1)[0]
    if re.search(CHANGE, q):
        return None
    if "margin" in q:
        if re.search(RATIO, q):
            return "rate"
        if "dollar" in q:
            return "amount"
        return None
    if re.search(OPERATING, q):
        if SALES.search(q):
            return None
        return "operating"
    if re.search(FLOW, q):
        return "flow"
    if re.search(COMP, q):
        return "compensation"
    if re.search(EXPENSE, q):
        return "expense"
    if re.search(BALANCE, q):
        return "balance"
    if SALES.search(q):
        return "sales"
    return None


def eligible_row(query: str, chunk: RetrievedChunk) -> bool:
    """Check intent only on the first matching cell, even if another row follows."""
    if not chunk.metadata.get("is_table"):
        return False
    year = fiscal_filter(query)
    if year != chunk.fiscal_year or len(covered_tickers(query)) > 1:
        return False
    q = query.lower()
    kind = _intent(q)
    if not kind:
        return False
    text = chunk.chunk_text.lower()
    cell = _matching_cell(q, text, year)
    if not cell:
        return False
    label, _, value = cell.groups()
    if ("%" in value) != (kind == "rate"):
        return False
    if kind == "operating":
        # Repeated identical cells use the first occurrence's heading.
        heading = next(h for match, h in _cells(text, year) if match[0] == cell[0])
        return bool(re.search(OPERATING, label + " " + heading))
    if kind == "balance":
        return bool(re.search(BALANCE, label) and not re.search(FLOW, label))
    if kind == "flow":
        return bool(re.search(FLOW, label))
    return True
