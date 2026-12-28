"""Strict, local arithmetic on column-aligned evidence from retrieved tables."""

import re
from calendar import month_abbr, month_name
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext
from itertools import pairwise
from uuid import UUID

from app.retrieval.models import RetrievedPassage

SCALES = {"units": 1, "thousands": 1000, "millions": 1000000, "billions": 1000000000}
DATE = re.compile(
    r"(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d{1,2}, *)?(20\d\d)"
)
VALUE = re.compile(r"([$€£¥]?)(\()?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?(2)\))(%?)")
EXCLUDE = re.compile(
    r"\b(?:forecast\w*|estimat\w*|project\w*|guidance|expected|outlook|approx\w*|pro forma|restated|per share)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Fact:
    ticker: str
    document: UUID
    source: UUID
    year: int
    section: str
    metric: str
    value: Decimal
    symbol: str
    scale: str
    row: str
    header: str


def _parse(p: RetrievedPassage) -> list[Fact]:
    text = p.text.strip()
    if (
        not p.is_table
        or not text.startswith("|")
        or not text.endswith("|")
        or EXCLUDE.search(text)
    ):
        return []
    rows = text.splitlines() if "\n" in text else re.split(r"(?<=\|)\s+(?=\|)", text)
    if not 3 <= len(rows) <= 250:
        return []
    if any(not row.startswith("|") or not row.endswith("|") for row in rows):
        return []
    fields = [[v.strip() for v in row[1:-1].split("|")] for row in rows]
    title, *dates = fields[0]
    if not 1 <= len(dates) <= 16 or any(len(f) != len(dates) + 1 for f in fields):
        return []
    if not all(re.fullmatch(r":?-{3,}:?", v) for v in fields[1]):
        return []
    years = {}
    for i, label in enumerate(dates):
        m = DATE.fullmatch(label)
        if m:
            if "," in label:
                month, day = label.split(",")[0].split()
                if month not in month_abbr and month not in month_name:
                    return []
                try:
                    date(int(m[1]), list(month_abbr).index(month[:3]), int(day))
                except ValueError:
                    return []
            years[i] = int(m[1])
        elif label.lower() not in {
            "change",
            "percentage change",
            "percentagechange",
            "% change",
            "$ change",
        }:
            return []
    if (
        not years
        or len(set(years.values())) != len(years)
        or max(years.values()) > p.fiscal_year
    ):
        return []
    scales = set(
        re.findall(r"\bin (thousands|millions|billions|units)\b", title.lower())
    )
    if len(scales) > 1 or re.search(
        r"\b(?:USD|CAD|JPY|EUR|GBP|CNY)\b", title, re.IGNORECASE
    ):
        return []
    base = next(iter(scales), "")
    section = re.sub(
        r"\(?\bin (?:thousands|millions|billions|units)\)?",
        "",
        title,
        flags=re.IGNORECASE,
    ).strip()
    if section.lower().strip(" ,()") in {"description", "except percentages"}:
        section = ""
    facts = []
    for row, (raw, *cells) in zip(rows[2:], fields[2:], strict=True):
        name = re.sub(r"(?: *\(\d+\))+$", "", raw.strip("*: ")).strip()
        if not any(cells):
            section = name
            continue
        if re.search(
            r"percentage|growth|mix|margin|%|ratio|per share", section, re.IGNORECASE
        ):
            continue
        if (
            not name
            or EXCLUDE.search(name)
            or not re.fullmatch(r"[\w ,&'’/().-]{1,120}", name)
        ):
            continue
        if any(not VALUE.fullmatch(cells[i]) for i in years):
            continue
        for i, y in years.items():
            v = VALUE.fullmatch(cells[i])
            assert v
            if len(cells[i]) > 20 or (v[1] and v[5]):
                continue
            scale = p.table_units.get((raw.lower(), str(y), cells[i].lstrip("$")), base)
            if base and scale != base or scale and scale not in SCALES:
                return []
            amount = Decimal(v[3].replace(",", "") + (v[4] or ""))
            if v[2]:
                amount = -amount
            facts.append(
                Fact(
                    p.ticker,
                    p.document_id,
                    p.chunk_id,
                    y,
                    section,
                    name,
                    amount,
                    v[5] or v[1],
                    scale,
                    row,
                    rows[0],
                )
            )
    return facts


def inventory(passages: list[RetrievedPassage]) -> list[Fact]:
    """Do not choose between conflicting occurrences of the same cell."""
    grouped = defaultdict(list)
    for p in passages:
        for f in _parse(p):
            grouped[
                f.ticker, f.document, f.year, f.section.casefold(), f.metric.casefold()
            ].append(f)
    return [items[0] for items in grouped.values() if len(items) == 1]


@dataclass(frozen=True)
class Calculation:
    text: str
    inputs: tuple[Fact, ...]

    @property
    def sources(self) -> tuple[UUID, ...]:
        return tuple(dict.fromkeys(f.source for f in self.inputs))


def _compatible(a: Fact, b: Fact) -> bool:
    if (a.document, a.ticker) != (b.document, b.ticker):
        return False
    if a.symbol != b.symbol and (
        a.source != b.source or {a.symbol, b.symbol} - {"", "$"}
    ):
        return False
    return a.scale == b.scale and (bool(a.scale) or a.source == b.source)


def _percent(n: Decimal, d: Decimal) -> str:
    with localcontext() as ctx:
        ctx.prec = 50
        return (
            str((100 * n / d).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) + "%"
        )


def _number(f: Fact) -> str:
    if f.symbol == "%":
        return f"{f.value:,}%"
    return f"{f.symbol}{f.value:,}"


def _unit(f: Fact) -> str:
    return f.scale or "reported units"


def _delta(a: Fact, b: Fact) -> Calculation | None:
    if not _compatible(a, b) or a.year >= b.year:
        return None
    title = " ".join(x for x in [a.section, a.metric] if x)
    diff = b.value - a.value
    unit = "percentage points" if a.symbol == "%" else _unit(a)
    text = f"Calculated {a.ticker} {title} FY{a.year} to FY{b.year} change {diff:+,} {unit} ({_number(b)} minus {_number(a)})"
    if a.value > 0 and b.value >= 0 and a.symbol != "%":
        text += f", growth {_percent(diff, a.value)}"
    return Calculation(text, (a, b))


def _mix(items: list[Fact]) -> list[Calculation]:
    # A product share needs an exact breakdown, not an arbitrary subset of sales.
    if len({f.source for f in items}) != 1:
        return []
    total = next((f for f in items if f.metric.lower() == "total net sales"), None)
    if not total or total.value <= 0:
        return []
    parts = [f for f in items if f is not total]
    if {f.metric.lower() for f in parts} != {
        "iphone",
        "mac",
        "ipad",
        "wearables, home and accessories",
        "services",
    } or len(parts) != 5:
        return []
    if (
        any(f.value < 0 or not _compatible(f, total) or f.symbol == "%" for f in parts)
        or sum(f.value for f in parts) != total.value
    ):
        return []
    return [
        Calculation(
            f"Calculated {f.ticker} FY{f.year} {f.metric} share of net sales {_percent(f.value, total.value)} ({_number(f)} / {_number(total)} in {_unit(total)})",
            (f, total),
        )
        for f in parts
    ]


def calculations(passages: list[RetrievedPassage]) -> list[Calculation]:
    facts = inventory(passages)
    series = defaultdict(list)
    products = defaultdict(list)
    segments = defaultdict(dict)
    for f in facts:
        if not re.fullmatch(r"[\w &'(),/.-]{0,100}", f.section) or EXCLUDE.search(
            f.section
        ):
            continue
        series[f.document, f.ticker, f.section, f.metric].append(f)
        if f.section.lower() in ("net sales by category", "", "net sales"):
            products[f.source, f.year].append(f)
        if f.section.lower() in (
            "net sales",
            "operating income",
            "operating income (loss)",
        ):
            segments[f.document, f.ticker, f.year, f.metric][f.section.lower()] = f
    out = []
    for group in series.values():
        ordered = sorted(group, key=lambda f: f.year)
        for a, b in pairwise(ordered):
            if diff := _delta(a, b):
                out.append(diff)
    for segment in segments.values():
        revenue = segment.get("net sales")
        income = segment.get("operating income") or segment.get(
            "operating income (loss)"
        )
        if (
            revenue
            and income
            and revenue.scale
            and income.scale
            and revenue.scale != income.scale
            and revenue.symbol == income.symbol
            and revenue.symbol != "%"
        ):
            # Normalize the denominator into the numerator's scale. Preserve the raw inputs.
            normalized = (
                revenue.value * Decimal(SCALES[revenue.scale]) / SCALES[income.scale]
            )
            if normalized > 0 and len(segment) == 2:
                out.append(
                    Calculation(
                        f"Calculated {income.ticker} FY{income.year} {income.metric} operating margin {_percent(income.value, normalized)} (operating income {_number(income)} {income.scale} / net sales {_number(revenue)} {revenue.scale})",
                        (income, revenue),
                    )
                )
            continue
        if (
            not revenue
            or not income
            or len(segment) != 2
            or revenue.value <= 0
            or income.symbol == "%"
            or not _compatible(income, revenue)
        ):
            continue
        out.append(
            Calculation(
                f"Calculated {income.ticker} FY{income.year} {income.metric} operating margin {_percent(income.value, revenue.value)} (operating income {_number(income)} / net sales {_number(revenue)} in {_unit(income)})",
                (income, revenue),
            )
        )
    mixes = defaultdict(list)
    for items in products.values():
        for calc in _mix(items):
            out.append(calc)
            mixes[calc.inputs[0].source].append(calc)
    for group in mixes.values():
        years = sorted({c.inputs[0].year for c in group})
        if len(years) < 2:
            continue
        by_year = {(a.year, a.metric): (a, b) for a, b in (c.inputs for c in group)}
        shifts = []
        for name in sorted({c.inputs[0].metric for c in group}):
            a, b = by_year[years[0], name]
            x, y = by_year[years[-1], name]
            if not _compatible(a, x) or not _compatible(b, y):
                continue
            with localcontext() as ctx:
                ctx.prec = 60
                shift = 100 * (x.value / y.value - a.value / b.value)
                shifts.append((abs(shift), name))
                line = f"Calculated {a.ticker} {name} FY{a.year} to FY{x.year} net sales mix change {shift.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):+} percentage points"
                if y.value > b.value:
                    line += f", contribution to net sales increase {_percent(x.value - a.value, y.value - b.value)}"
                out.append(Calculation(line, (a, b, x, y)))
        if len(shifts) == 5:
            ordered = sorted(shifts, reverse=True)
            if ordered[0][0] > ordered[1][0]:
                out.append(
                    Calculation(
                        f"Calculated {a.ticker} FY{a.year} to FY{x.year} largest absolute net sales mix shift was {ordered[0][1]}",
                        tuple(f for c in group for f in c.inputs),
                    )
                )
    return out
