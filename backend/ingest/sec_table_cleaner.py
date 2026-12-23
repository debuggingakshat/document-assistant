"""Dedicated SEC EDGAR HTML Table Normalizer.

Transforms nested, spacer-bloated SEC EDGAR HTML tables into clean,
semantic HTML tables optimized for Docling markdown export, RAG chunking,
and senior equity research analyst readability.
"""

import re
import warnings
from typing import NamedTuple

from bs4 import BeautifulSoup, Tag, XMLParsedAsHTMLWarning

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

CURRENCY_SYMBOLS = ("$", "€", "£", "¥")


def _clean_cell_text(text: str) -> str:
    """Normalize cell whitespace, non-breaking spaces, and unicode dashes."""
    t = text.replace("\xa0", " ").replace("\u200b", "").strip()
    t = re.sub(r"\s+", " ", t)
    if t in ("—", "–", "- -", "— —"):
        return "—"
    return t


def _merge_split_cells(raw_cells: list[str]) -> list[str]:
    """Merge split currency symbols, percentages, and negative parentheses into single cells."""
    merged: list[str] = []
    i = 0
    n = len(raw_cells)

    while i < n:
        val = raw_cells[i]

        if val == "(" and i + 1 < n and re.match(r"^[\d.]", raw_cells[i + 1]):
            merged.append(val + raw_cells[i + 1])
            i += 2
            continue

        # 1. Currency symbol followed by number
        if val in CURRENCY_SYMBOLS and i + 1 < n:
            next_val = raw_cells[i + 1]
            if re.match(r"^[\(\d—\-]", next_val):
                merged.append(val + next_val)
                i += 2
                continue
            else:
                merged.append(val)

        # 2. Percentage sign attached to previous number
        elif val == "%" and merged:
            merged[-1] = merged[-1] + "%"

        # 3. Closing parenthesis or )% attached to previous number
        elif val in (")", ")%") and merged and not merged[-1].endswith(")"):
            merged[-1] = merged[-1] + val

        # 4. Multiplier / pts notation attached to previous number
        elif val in ("pts", "pts.", "bps") and merged:
            merged[-1] = merged[-1] + " " + val

        # 5. Up / Down directional indicator followed by number or percentage
        elif (
            val in ("Up", "Down")
            and i + 1 < n
            and re.match(r"^[\d\.\+\-\(]", raw_cells[i + 1])
        ):
            merged.append(f"{val} {raw_cells[i + 1]}")
            i += 2
            continue

        else:
            merged.append(val)

        i += 1

    return merged


class Cell(NamedTuple):
    start: int
    end: int
    text: str


def _grid(table: Tag) -> list[list[Cell]]:
    """Keep physical SEC column coordinates until header groups are resolved."""
    rows = []
    active: dict[int, tuple[int, Cell]] = {}
    for index, tr in enumerate(table.find_all("tr")):
        active = {k: v for k, v in active.items() if v[0] > index}
        row = [cell for _, cell in active.values()]
        position = 0
        for tag in tr.find_all(["th", "td"], recursive=False):
            while position in active:
                position = active[position][1].end
            end = position + int(tag.get("colspan", 1))
            cell = Cell(position, end, _clean_cell_text(tag.get_text()))
            row.append(cell)
            span = int(tag.get("rowspan", 1))
            if span > 1:
                active[position] = (index + span, cell)
            position = end
        if any(c.text for c in row):
            rows.append(sorted(row))
    return rows


def _header_index(rows: list[list[Cell]]) -> int:
    for index, row in enumerate(rows[:4]):
        if any(re.search(r"\b(?:19|20)\d{2}\b", c.text) for c in row[1:]):
            return index
        if any(re.match(r"^[$(]?\d", c.text) for c in row[1:]):
            break
    return 0


def _column_text(group: list[Cell]) -> str:
    return " ".join(_merge_split_cells([c.text for c in group if c.text]))


def clean_sec_table(table_tag: Tag, soup: BeautifulSoup) -> Tag | None:
    rows = _grid(table_tag)
    if not rows:
        return None
    if len(rows) == 1 or not any(
        re.search(r"\d", c.text) for row in rows for c in row[1:]
    ):
        plain = " ".join(c.text for row in rows for c in row if c.text)
        if len(plain) <= 30 or plain.startswith("Table of Contents"):
            return None
        paragraph = soup.new_tag("p")
        paragraph.string = plain
        return paragraph

    idx = _header_index(rows)
    leaf = rows[idx]
    body = rows[idx + 1 :]
    # Drop layout spacers only if unused across the entire table.
    columns = [
        c
        for c in leaf
        if c.text
        or any(v.text and c.start <= v.start < c.end for row in body for v in row)
    ]
    if not columns or not body:
        return None
    header = []
    for col in columns:
        labels = [
            c.text
            for row in rows[:idx]
            for c in row
            if c.text and c.start <= col.start < c.end
        ]
        header.append(" ".join(dict.fromkeys(filter(None, [*labels, col.text]))))
    if not header[0]:
        header[0] = "Description"

    preceding = table_tag.find_previous(string=lambda value: value.strip())
    if preceding and not preceding.find_parent("table"):
        caption = re.search(
            r"\((?:dollars )?in (?:thousands|millions|billions|trillions)\b[^()]*\):?\s*$",
            str(preceding),
            re.IGNORECASE,
        )
        if caption and not re.search(
            r"\bin (?:thousands|millions|billions|trillions)\b",
            header[0],
            re.IGNORECASE,
        ):
            header[0] += " " + caption[0].strip().rstrip(":")

    cleaned_rows = []
    for row in body:
        values = [c.text for c in row if c.text]
        if (
            not cleaned_rows
            and len(values) == 1
            and re.search(
                r"\bin (?:thousands|millions|billions)\b", values[0], re.IGNORECASE
            )
        ):
            header[0] += " " + values[0]
            continue
        if row[-1].end != leaf[-1].end or len(columns) == 1:
            # Some sources add currency cells without a corresponding colspan.
            result = _merge_split_cells([c.text for c in row])
        else:
            result = [
                _column_text([v for v in row if c.start <= v.start < c.end])
                for c in columns
            ]
        cleaned_rows.append(result)
    max_cols = max([len(header), *map(len, cleaned_rows)])

    clean_table = soup.new_tag("table")
    clean_table["border"] = "1"
    thead = soup.new_tag("thead")
    clean_table.append(thead)

    header_row_tag = soup.new_tag("tr")
    if (
        len(header) < max_cols
        and header[0] != "Description"
        and re.search(r"\b(?:19|20)\d{2}\b", header[0])
    ):
        header = ["Description"] + header + [""] * (max_cols - len(header) - 1)
    else:
        header = header + [""] * (max_cols - len(header))

    for h in header:
        th = soup.new_tag("th")
        th.string = h
        header_row_tag.append(th)
    thead.append(header_row_tag)

    tbody = soup.new_tag("tbody")
    clean_table.append(tbody)

    for r in cleaned_rows:
        tr = soup.new_tag("tr")
        if len(r) == 1:
            td = soup.new_tag("td")
            b = soup.new_tag("strong")
            b.string = r[0]
            td.append(b)
            td["colspan"] = str(max_cols)
            tr.append(td)
        else:
            padded = r + [""] * (max_cols - len(r))
            for item in padded:
                td = soup.new_tag("td")
                td.string = item
                tr.append(td)
        tbody.append(tr)

    return clean_table


def clean_sec_html(html_content: str) -> str:
    """Pre-process SEC EDGAR HTML to normalize tables and eliminate layout bloat.

    Args:
        html_content: Raw SEC HTML filing text.

    Returns:
        Sanitized HTML string ready for Docling document conversion.
    """
    soup = BeautifulSoup(html_content, "lxml")

    # 1. Fix letter-spacing kerning artifacts (e.g. "INC OME STATEMENTS")
    for span in soup.find_all(
        "span", style=re.compile(r"letter-spacing", re.IGNORECASE)
    ):
        txt = span.get_text()
        if txt and re.match(r"^([A-Za-z]\s+)+[A-Za-z]$", txt.strip()):
            span.string = txt.replace(" ", "")

    # 2. Process all table tags
    tables = reversed(soup.find_all("table"))
    for t in tables:
        cleaned = clean_sec_table(t, soup)
        if cleaned is not None:
            t.replace_with(cleaned)
        else:
            t.decompose()

    return str(soup)
