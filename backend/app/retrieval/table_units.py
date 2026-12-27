"""Recover scale from year columns in the same filing's original Markdown tables."""

import re

Cell = tuple[str, str, str]
# Retain accounting parentheses so a positive amount cannot inherit an outflow's scale.
_AMOUNT = r"(?:\d{1,3}(?:,\d{3})+|\(\d{1,3}(?:,\d{3})+\))"


def table_units(markdown: str) -> dict[Cell, str]:
    found: dict[Cell, set[str]] = {}
    years: dict[int, str] = {}
    scale = ""
    caption = ""
    for line in markdown.splitlines():
        if not line.startswith("|"):
            years = {}
            scale = ""
            if line.strip():
                match = re.search(
                    r"\((?:dollars )?in (thousands|millions|billions|trillions)\):\s*$",
                    line.lower(),
                )
                if not match:
                    match = re.fullmatch(
                        r"\(in (thousands|millions|billions|trillions)\)", line.strip().lower()
                    )
                caption = match[1] if match else ""
            continue
        cells = [field.strip(" *$").lower() for field in line.strip("|").split("|")]
        if not cells:
            continue
        header = re.search(r"\bin (thousands|millions|billions|trillions)\b", cells[0])
        if header or caption:
            columns = {i: c for i, c in enumerate(cells) if re.fullmatch(r"20\d\d", c)}
            if columns or header:
                scale = header[1] if header else caption
                years = columns
                caption = ""
            elif any(c.strip("-:") for c in cells):
                caption = ""
        elif scale and cells[0]:
            for i, year in years.items():
                if i < len(cells) and re.fullmatch(_AMOUNT, cells[i]):
                    key = (cells[0], year, cells[i])
                    found.setdefault(key, set()).add(scale)
    return {
        key: next(iter(values)) for key, values in found.items() if len(values) == 1
    }


def cell_scale(quote: str, units: dict[Cell, str]) -> str | None:
    cells = re.findall(
        rf"(?:^|\. |\n)([^.\n]+?), (20\d\d) = \$?({_AMOUNT})\.(?= |$|\n)", quote
    )
    scales = {
        units.get((name.strip().lower(), year, value)) for name, year, value in cells
    }
    return scales.pop() if len(scales) == 1 else None
