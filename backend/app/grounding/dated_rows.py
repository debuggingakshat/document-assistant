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


_PRODUCT_SALES = re.compile(
    r"(?:Apple(?:'s)? |AAPL )?(iPhone|Services|Mac|iPad|Wearables) "
    r"(?:(?:accounted for|represented|was) (\d{1,3}(?:\.\d{1,2})?)% of (?:total )?net sales"
    r"|net sales (?:were|was) \$([\d,]+)) in (?:FY)?(20\d\d)\s*\.?",
    re.IGNORECASE,
)


def verified_product_sales(statement: str, table: str) -> bool | None:
    """Check a product share against one complete, reconciled net sales column."""
    claim = _PRODUCT_SALES.fullmatch(statement.strip())
    if not claim:
        return None
    product, percent, reported, year = claim.groups()
    # Reject extra sections, repeated headings and skipped or duplicate rows.
    # The complete table contains a header, divider, five products and a total.
    if len(re.split(r"(?<=\|)\s+(?=\|)", table)) != 8:
        return False
    rows = dated_rows(table)
    if len(rows) != 6:
        return False
    amounts = {}
    for rendered in rows.values():
        label, _, cells = rendered.partition(" — ")
        # SEC rows can carry consecutive footnotes such as "(1)(2)".
        label = re.sub(r"(?: *\(\d+\))+$", "", label).lower()
        if label == "wearables, home and accessories":
            label = "wearables"
        value = re.search(
            rf"(?:^| · ){year}: \$?(\d{{1,3}}(?:,\d{{3}})+|\d{{1,16}})(?: · |$)", cells
        )
        if not value or label in amounts or len(value[1]) > 21:
            return False
        amounts[label] = int(value[1].replace(",", ""))
    total = amounts.pop("total net sales", 0)
    if set(amounts) != {"iphone", "mac", "ipad", "wearables", "services"}:
        return False
    if not total or total != sum(amounts.values()):
        return False
    amount = amounts[product.lower()]
    if reported:
        return reported in {str(amount), f"{amount:,}"}
    # Round half up at the precision displayed by the answer.
    scale = 10 ** len(percent.partition(".")[2])
    return (200 * amount * scale + total) // (2 * total) == int(percent.replace(".", ""))
