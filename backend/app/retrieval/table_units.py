"""Recover scale from year columns in the same filing's original Markdown tables."""

import re

Cell = tuple[str, str, str]


def table_units(markdown: str) -> dict[Cell, str]:
    found: dict[Cell, set[str]] = {}
    years: dict[int, str] = {}
    scale = ""
    for line in markdown.splitlines():
        if not line.startswith("|"):
            years = {}
            scale = ""
            continue
        cells = [field.strip(" *$").lower() for field in line.strip("|").split("|")]
        if not cells:
            continue
        header = re.search(r"\bin (millions|billions|trillions)\b", cells[0])
        if header:
            scale = header[1]
            years = {i: c for i, c in enumerate(cells) if re.fullmatch(r"20\d\d", c)}
        elif scale and cells[0]:
            for i, year in years.items():
                if i < len(cells) and re.fullmatch(r"\d{1,3}(?:,\d{3})+", cells[i]):
                    key = (cells[0], year, cells[i])
                    found.setdefault(key, set()).add(scale)
    return {
        key: next(iter(values)) for key, values in found.items() if len(values) == 1
    }


def cell_scale(quote: str, units: dict[Cell, str]) -> str | None:
    cells = re.findall(
        r"(?:^|\. |\n)([^.\n]+?), (20\d\d) = \$?([\d,]+)\.(?= |$|\n)", quote
    )
    scales = {
        units.get((name.strip().lower(), year, value)) for name, year, value in cells
    }
    return scales.pop() if len(scales) == 1 else None
