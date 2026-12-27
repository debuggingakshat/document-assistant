"""Bind exact copied rows to the dated columns of one Markdown table."""

import re

_DATE = re.compile(
    r"(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{1,2}, )?(20\d\d)"
)
_CHANGE = {"Change", "PercentageChange", "Percentage Change"}
_NUMBER = re.compile(r"[$€£¥]?(\()?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?(?(1)\))%?")
_LABEL = re.compile(r"[\w &,()/'’-]+")


def dated_rows(table: str) -> dict[str, str]:
    """Return only unambiguous rows. Preserve dates, scales, signs and order."""
    if (
        not table.startswith("|")
        or not table.endswith("|")
        or re.search(
            r"\b(?:forecast\w*|estimates?|estimated|projected|guidance|outlook)\b",
            table,
            re.IGNORECASE,
        )
    ):
        return {}
    # The local filing replay flattens newlines between Markdown rows.
    header = re.match(r"\|([^\n]+?\|)\s*\|:?-{3}", table)
    if not header:
        return {}
    title, *columns = [c.strip() for c in header[1][:-1].split("|")]
    if not _LABEL.fullmatch(title):
        return {}
    years = []
    for column in columns:
        date = _DATE.fullmatch(column)
        if date:
            years.append(date[1])
        elif column not in _CHANGE:
            return {}
    if len(set(years)) != len(years) or len(years) < 2:
        return {}

    width = len(columns) + 1
    parts = table.split("|")
    rows = {}
    seen = set()
    section = ""
    for start in range(width + 1, len(parts) - 1, width + 1):
        cells = parts[start + 1 : start + 1 + width]
        if parts[start].strip() or len(cells) != width or any("\n" in c for c in cells):
            break
        label, *values = [c.strip() for c in cells]
        if start == width + 1:
            if not all(re.fullmatch(r":?-{3,}:?", c) for c in [label, *values]):
                return {}
            continue
        if any(_DATE.fullmatch(v) for v in values) and all(
            _DATE.fullmatch(v) or v in _CHANGE for v in values
        ):
            break
        if not any(values):
            section = label.strip("*: ")
            continue
        if not _LABEL.fullmatch(label) or (section and not _LABEL.fullmatch(section)):
            continue
        # Keep a missing percentage literal. It cannot stand in for a dated amount.
        if not all(
            _NUMBER.fullmatch(value) or (column in _CHANGE and value == "-%")
            for column, value in zip(columns, values, strict=True)
        ):
            continue
        raw = "|" + "|".join(cells) + "|"
        if raw in seen:
            rows.pop(raw, None)
            continue
        seen.add(raw)
        prefix = " · ".join(
            v for v in (title if title != "Description" else "", section, label) if v
        )
        amounts = " · ".join(
            f"{key}: {value}" for key, value in zip(columns, values, strict=True)
        )
        rows[raw] = f"{prefix} — {amounts}"
    return rows
