"""Require distinct requested measures in the same financial table and scope."""

import re
from collections.abc import Iterator

from app.issuers import covered_tickers
from app.periods import fiscal_filter
from app.retrieval.financial_rows import COMP, EXCLUSION, SCOPE, words
from app.retrieval.models import RetrievedChunk

CELL = re.compile(
    r"(?:^|(?<=\. )|(?<=\n))([a-z][^=.\n]{0,90}?), "
    r"(?:[a-z]+ \d{1,2},\s*)?(20\d\d) = ([^\n]*?)\.(?=\s|$)"
)
AMOUNT = re.compile(r"\(?\$?[\d,]+(?:\.\d+)?\)?")
SALES = r"(?:net )?(?:sales|revenues?)"
PROFIT = r"operating (?:profit|income|loss)(?: \(loss\))?"


def _measure(label: str) -> str:
    if re.fullmatch(SALES, label):
        return "sales"
    if re.fullmatch(PROFIT, label):
        return "profit"
    return ""


def _requested(label: str, q: str) -> str:
    # Canonicalize cash-flow labels before counting distinct measures.
    if re.fullmatch(
        r"(?:payments for |cash )?dividends?(?: and dividend equivalents)?", label
    ):
        return "dividends" if re.search(r"\bdividends?\b", q) else ""
    if re.fullmatch(
        r"(?:common stock |share )?repurchases?(?: of common stock)?", label
    ):
        return "repurchases" if re.search(r"\b(?:buybacks?|repurchases?)\b", q) else ""
    terms = set(re.findall(r"[a-z]+", label)) - {
        "of",
        "and",
        "the",
        "to",
        "from",
        "for",
        "on",
        "in",
    }
    if len(terms) >= 2 and terms <= set(re.findall(r"[a-z]+", q)):
        return " ".join(sorted(terms))
    return ""


def _has_pair(query: str, text: str, fiscal_year: int) -> bool:
    year = fiscal_filter(query)
    q = query.lower()
    if year != fiscal_year or len(covered_tickers(q)) > 1 or " = " not in text:
        return False
    if not re.search(r"\b(?:and|both|between|separate|versus)\b", q) or re.search(
        r"\b(?:growth|grew|grow|why|drivers?|excluding)\b", q
    ):
        return False
    segment = bool(re.search(rf"\b{SALES}\b", q) and re.search(rf"\b{PROFIT}\b", q))
    header = ""
    found: dict[str, set[str]] = {}
    for label, period, value in CELL.findall(text.lower()):
        if int(period) != year:
            continue
        label = re.sub(r" \([a-z0-9]\)$", "", label.rstrip(":"))
        if not value:
            header = label
            continue
        if not AMOUNT.fullmatch(value):
            continue
        if segment:
            # Either the measure or the segment can occupy the header.
            metric, subject = _measure(label), header
            if not metric:
                metric, subject = _measure(header), label
            if (
                not metric
                or not subject
                or not re.search(rf"\b{re.escape(subject)}\b", q)
            ):
                continue
        else:
            metric, subject = _requested(label, q), header
            if not metric:
                continue
        matches = found.setdefault(subject, set())
        if any(
            set(metric.split()) <= set(old.split())
            or set(old.split()) <= set(metric.split())
            for old in matches
        ):
            continue
        matches.add(metric)
        if len(matches) >= 2:
            return True
    return False


def _blocks(text: str) -> Iterator[tuple[str, str]]:
    """Keep contiguous cells together across periods and segment subheadings."""
    start = end = 0
    caption = ""
    for cell in CELL.finditer(text):
        gap = text[end : cell.start()].strip()
        # Unparsed columns (e.g. percentage change) can interrupt a row.
        if gap and not all(" = " in s for s in re.split(r"\.\s+|\n+", gap)):
            if end:
                yield caption, text[start:end]
            caption = gap.splitlines()[-1]
            start = cell.start()
        end = cell.end()
    if end:
        yield caption, text[start:end]


def joint_measures(query: str, chunk: RetrievedChunk) -> bool:
    """Require the pair both in the full query and before any exclusion."""
    text = chunk.chunk_text
    year = chunk.fiscal_year
    if " = " not in text or not _has_pair(query, text, year):
        return False
    positive = EXCLUSION.split(query.lower(), maxsplit=1)[0].strip()
    if fiscal_filter(positive) is None:
        positive += f" FY{year}"
    if not _has_pair(positive, text, year):
        return False
    # A caption can narrow otherwise identical row labels to a different schedule.
    for caption, cells in _blocks(text.lower()):
        if not _has_pair(positive, cells, year):
            continue
        if re.search(COMP, caption) and not re.search(COMP, positive):
            continue
        if any(
            words(s) not in words(positive)
            for s in SCOPE.findall(caption)
            if not re.search(COMP, s)
        ):
            continue
        return True
    return False
