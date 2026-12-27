"""Fiscal periods in the FY2021–2025 demo corpus."""

import re

_YEAR = re.compile(r"\b(?:FY\s*(\d{2}|\d{4})|(?<!\$)((?:19|20)\d{2}))\b", re.IGNORECASE)
_SHORT_RANGE = re.compile(
    r"\b(?:FY\s*)?(?:\d{4}|\d{2})\s*[-–—/]\s*\d{2}\b", re.IGNORECASE
)
_LATEST = re.compile(
    r"\b(?:latest|most recent)\s+(?:annual report|filing|10[- ]?k|fiscal year)\b",
    re.IGNORECASE,
)
_YEAR_ONLY = re.compile(
    r"(?:what about |how about |and |in )?(?:FY\s*\d{2,4}|(?:19|20)\d{2})[?.]?",
    re.IGNORECASE,
)


def year_only(text: str) -> bool:
    return bool(_YEAR_ONLY.fullmatch(text.strip()))


def asks_for_latest_filing(text: str) -> bool:
    return bool(_LATEST.search(text))


def has_period(text: str) -> bool:
    return bool(_YEAR.search(text) or _LATEST.search(text))


def explicit_years(text: str) -> set[int]:
    years = set()
    for match in _YEAR.finditer(text):
        digits = match[1] or match[2]
        years.add(int(digits) + (2000 if len(digits) == 2 else 0))
    return years


def fiscal_filter(text: str) -> int | None:
    # Keep unsupported single years exact so they can't silently return another year.
    if _SHORT_RANGE.search(text):
        return None
    years = explicit_years(text)
    if asks_for_latest_filing(text):
        years.add(2025)
    return next(iter(years)) if len(years) == 1 else None


def change_period(question: str, year: int) -> str | None:
    if not has_period(question):
        return f"{question.rstrip('?')} in FY{year}?"
    if fiscal_filter(question) is None:
        return None
    revised = _LATEST.sub(r"FY" + str(year) + " filing", question)
    return _YEAR.sub(lambda m: f"FY{year}" if m[1] else str(year), revised)
