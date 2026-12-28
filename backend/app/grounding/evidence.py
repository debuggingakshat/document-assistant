"""Structural checks for inline filing evidence and covered issuers."""

import re
import uuid
from bisect import bisect_left
from collections.abc import Iterator
from itertools import pairwise

from app.assistant.schemas import CitationItem, GroundedAnswer
from app.financial_rows import compatible_subjects, matches_row
from app.grounding.dated_rows import dated_rows, verified_product_sales
from app.grounding.financial import calculations
from app.issuers import (
    CLAIM_BREAK,
    QUOTE_BREAK,
    claim_text,
    covered_tickers,
    join_suffix_wraps,
    licensing_counterparty,
    terminal_partner_reporter,
)
from app.retrieval.models import RetrievedPassage

FIGURE_ERROR = "A reported figure lacks support in its cited excerpt."
CAUSE_ERROR = "A causal assertion must quote its cited statement verbatim."
MALFORMED_MARKER = "Malformed citation marker."
INLINE_ERROR = "A filing claim lacks a matching inline issuer citation."
NO_SOURCE_ERROR = "A filing answer requires at least one verified citation."
_MARKER = re.compile(r"\[\^[1-9][0-9]{0,9}\]")
_RATE_PATTERN = r"percent(?:age)?\s+points?|basis\s+points?|percent|bps?|pp"
_RATE_UNITS = {"%", "bps", "pp"}
_FIGURE = re.compile(
    r"[$€£¥]\s*\d|\d,\d{3}\b"
    rf"|\d\s*(?:%|(?:thousand|million|billion|trillion|{_RATE_PATTERN})\b)",
    re.IGNORECASE,
)
_REPORTED = re.compile(
    r"\b(?:reported|earned|generated|grew|increased|decreased|declined|rose|fell|"
    r"expanded|reached|recorded|spent|paid|sold|repurchased|launched|acquired|"
    r"makes|operates|manufactures|announced|disclosed|sells|owns|produces|develops|derives)\b",
    re.IGNORECASE,
)
# Retrieval covers excerpts. It cannot establish absence across a whole report.
_FILING_ABSENCE = re.compile(
    r"\b(?:10[-‑ ]?k|annual report|filing)\s+"
    r"(?:(?:does|did)\s+not|doesn['’]t|didn['’]t|never)\s+"
    r"(?:explicitly\s+)?(?:state|mention|disclose|report|attribute|say|identify|provide)\b",
    re.IGNORECASE,
)
_NO_EVIDENCE = re.compile(
    r"\b(?:cannot (?:verify|confirm|determine|find)|(?:not|never) (?:reported|disclosed|provided)|"
    r"(?:did|does) not (?:report|disclose|provide))\b",
    re.IGNORECASE,
)
_METRIC = re.compile(
    r"\b(?:revenue|sales|income|margin|profit|earnings|spending|expenses|costs|cash flow|capex)\b",
    re.IGNORECASE,
)


def valid_label(label: str) -> bool:
    # The database stores citation_index as a signed PostgreSQL integer.
    return bool(_MARKER.fullmatch(label)) and int(label[2:-1]) <= 2_147_483_647


def inline_markers(text: str) -> set[str]:
    # A Markdown footnote definition is not a reference in the answer body.
    return {
        m.group() for m in _MARKER.finditer(text) if not text.startswith(":", m.end())
    }


def states_evidence_gap(text: str) -> bool:
    return bool(_NO_EVIDENCE.search(text))


def _needs_marker(text: str, issuers: set[str], *, filing: bool, refusal: bool) -> bool:
    """Identify likely issuer assertions without treating every example as a filing."""
    figure = bool(_FIGURE.search(text))
    metric = bool(_METRIC.search(text))
    reported = bool(_REPORTED.search(text))

    if refusal and not figure and states_evidence_gap(text):
        return False
    if text.endswith("?") and not figure:
        return False
    if issuers and (figure or reported):
        return True
    if (
        metric
        and (issuers or re.search(r"\bthe company\b", text, re.IGNORECASE))
        and re.search(r"\b(?:was|were|is|are|has|had)\b|\d", text, re.IGNORECASE)
    ):
        return True
    if not filing:
        return False
    if metric and (figure or reported):
        return True
    if reported and re.match(r"(?:it|its|they|their)\b", text, re.IGNORECASE):
        return True
    return figure and ("|" in text or refusal or text.startswith(("- ", "* ", "• ")))


_CODE = r"(?:USD|EUR|GBP|JPY|CNY|INR|CAD|AUD|NZD|HKD|SGD|CHF)"
_AMOUNT = re.compile(
    r"(?<![\d.,])(?P<open>\([ \t]*)?(?P<sign>[-−])?"
    rf"(?P<currency>(?:[$€£¥₹]|\b{_CODE})[ \t]*)?"
    r"(?P<inner>[-−])?(?P<number>\d+(?:,\d{3})*(?:\.\d+)?)"
    rf"(?P<close>[ \t]*\)(?=%))?(?:\s*(?P<unit>%|(?:thousand|million|billion|trillion|{_RATE_PATTERN}|[kmbt])\b))?"
    rf"(?:[ \t]+(?P<code>{_CODE})\b(?![ \t]+[-−]?\d))?"
    r"(?P<end_paren>[ \t]*\))?",
    re.IGNORECASE,
)
_SCALE = {"k": "thousand", "m": "million", "b": "billion", "t": "trillion"}


def _unit(raw: str) -> str:
    unit = raw.lower()
    if unit.startswith("percent") and unit != "percent":
        return "pp"
    if unit.startswith("basis") or unit == "bp":
        return "bps"
    if unit == "percent":
        return "%"
    return _SCALE.get(unit, unit)


def _signed_number(match: re.Match[str]) -> str:
    # Accounting statements use both (12)% and (12%) for negative percentages.
    parenthesized = match["open"] and (match["close"] or match["end_paren"])
    number = match["number"].replace(",", "")
    return "-" + number if match["sign"] or match["inner"] or parenthesized else number


_MOVEMENT = re.compile(
    r"\b(?:(?P<down>fall|fell|declined?|decreased?|dropped|narrowed|down)|"
    r"rose|grew|increased?|widened|up|growth|rise)"
    r"(?:\s+(?:by|of|to))?\s*$",
    re.IGNORECASE,
)
_LOSS = re.compile(
    r"\bloss(?:es)?(?:\s+(?:of|was|were|totaled|reached))?\s*[:=]?\s*$", re.IGNORECASE
)


def _loss_amount(number: str, label: str) -> str:
    if _LOSS.search(label):
        return "-" + number.removeprefix("-")
    return number


_QUALIFIER = re.compile(
    r"(?P<minimum>\b(?:at least|no less than)|≥|>=)|"
    r"(?P<maximum>\b(?:at most|no more than|up to)|≤|<=)|"
    r"(?P<above>\b(?:more than|greater than|over|above)|>)|"
    r"(?P<below>\b(?:less than|under|below)|<)|"
    r"(?P<estimate>\b(?:approximately|approx\.?|about|around|roughly)|[~≈])",
    re.IGNORECASE,
)


def _qualifier(prefix: str) -> re.Match[str] | None:
    return next(
        (m for m in _QUALIFIER.finditer(prefix) if m.end() == len(prefix)), None
    )


def _leading_bound(prefix: str) -> re.Match[str] | None:
    return _qualifier(
        re.sub(r"\b(?:between|from)$", "", prefix, flags=re.IGNORECASE).rstrip()
    )


def _compatible_bound(claim: str | None, source: str | None) -> bool:
    # Rounding an exact figure is conservative. Dropping an estimate is not.
    if source and source.startswith("range:"):
        return claim in (source, "estimate:" + source)
    return claim == source or (source is None and claim == "estimate")


def _direction(match: re.Match[str], before: str) -> tuple[str, int]:
    # A loss is negative income, but a narrowing loss describes a movement.
    after = match.string[match.end() : match.end() + 20]
    number = _signed_number(match)
    movement = _MOVEMENT.search(before)
    if movement:
        if movement[0].lower().endswith(" to"):
            number = _loss_amount(number, before[: movement.start()])
        return number, -1 if movement["down"] else 1
    if re.match(r"\s+(?:(?:net|operating) )?loss\b", after, re.IGNORECASE):
        number = "-" + number.removeprefix("-")
    return _loss_amount(number, before), 0


_TRAILING = re.compile(
    r"\s+(?:(?P<minimum>or (?:more|higher|above))|"
    r"(?P<maximum>or (?:less|lower|below|fewer))|"
    r"(?P<estimate>approximately|roughly))\b",
    re.IGNORECASE,
)


def _ranges(
    text: str, amounts: list[re.Match[str]]
) -> Iterator[tuple[int, int, str, str]]:
    """Bind both endpoints to the same pair, even when only the last has a unit."""
    for left, right in pairwise(amounts):
        if not (_currency(left) or _currency(right) or left["unit"] or right["unit"]):
            continue
        join = text[left.end() : right.start()].strip().lower()
        prefix = text[max(0, left.start() - 50) : left.start()].lower().rstrip()
        inner = _qualifier(join)
        if inner:
            join = join[: inner.start()].rstrip()
        if not join and right["sign"] == "-" and left.end() == right.start():
            join = "-"
        if join == "and":
            if not prefix.endswith("between"):
                continue
        elif join not in {"to", "–", "—", "-"}:
            continue
        if join == "to" and re.search(
            r"\b(?:rose|fell|grew|increased|decreased|declined) from$", prefix
        ):
            continue
        first = _signed_number(left)
        last = _signed_number(right)
        if join == "-" and left.end() == right.start():
            last = last.removeprefix("-")
        unit = _unit(right["unit"] or left["unit"] or "")
        # A single symbol can cover both endpoints. Keep distinct symbols
        # in order when a source explicitly supplies both.
        left_currency = _currency(left) or _currency(right)
        right_currency = _currency(right) or left_currency
        key = f"range:{left_currency}{first}:{right_currency}{last}:{unit}"
        # Keep endpoint restrictions on the pair so neither end can be
        # borrowed from another occurrence with different bounds.
        leading = _leading_bound(prefix)
        trailing = _trailing(right)
        bounds = (
            leading.lastgroup if leading else None,
            inner.lastgroup if inner else None,
            trailing,
        )
        if any(bounds):
            if set(bounds) <= {None, "estimate"}:
                key = "estimate:" + key
            else:
                key = f"bounded:{bounds}:{key}"
        yield left.start(), right.start(), key, unit


def _trailing(match: re.Match[str]) -> str | None:
    suffix = _TRAILING.match(match.string, match.end())
    return suffix.lastgroup if suffix else None


def _currency(match: re.Match[str]) -> str:
    raw = (match["currency"] or "").strip().upper()
    prefix = {"€": "EUR", "£": "GBP", "₹": "INR"}.get(raw, raw)
    code = (match["code"] or "").upper()
    if not code or not prefix or prefix == code:
        return prefix or code
    if prefix == "$" and code in {"USD", "CAD", "AUD", "NZD", "HKD", "SGD"}:
        return code
    if prefix == "¥" and code in {"JPY", "CNY"}:
        return code
    return f"{prefix}/{code}"


def _compatible_currency(claim: str, source: str) -> bool:
    # Filing tables often omit repeated symbols. Reject explicit conflicts.
    return not claim or not source or claim == source


_TABLE_SCALE = re.compile(
    r"\bin (thousands|millions|billions|trillions)\b", re.IGNORECASE
)


# Preserve offsets while excluding SEC identifiers from both claims and evidence.
_FILING_ID = re.compile(r"\b(?:Item\s+1B|Rule\s+10b[-–‑]5)\b", re.IGNORECASE)


def _amount_matches(text: str) -> Iterator[re.Match[str]]:
    masked = _FILING_ID.sub(lambda m: "x" * len(m[0]), text)
    return _AMOUNT.finditer(masked)


def _amounts(text: str, *, claim: bool) -> list[tuple[str, str, int, str | None, str]]:
    values = []
    # A table may contain multiple scales. Resolve them at the selected cell.
    table_unit = (
        None
        if "|" in text or _FLAT_CELL.search(text)
        else _TABLE_SCALE.search(text.lower())
    )
    matches = list(_amount_matches(text))
    pairs = {}
    for left, right, key, shared_unit in _ranges(text, matches):
        pairs[left] = pairs[right] = (key, shared_unit)
    for index, match in enumerate(matches):
        pair, shared_unit = pairs.get(match.start(), (None, ""))
        # A standalone 10K can name a filing. Keep $10K and endpoints like 5–10K.
        if not pair and match[0].lower() == "10k":
            continue
        unit = (match["unit"] or shared_unit).lower()
        if claim and not (pair or _currency(match) or unit or "," in match["number"]):
            continue
        if not unit and table_unit:
            unit = table_unit[1][:-1]
        before = text[max(0, match.start() - 60) : match.start()].rstrip(" *")
        bound = _qualifier(before)
        if bound:
            before = before[: bound.start()].rstrip()
        number, movement = _direction(match, before)
        if (
            pair
            and match["sign"] == "-"
            and index > 0
            and matches[index - 1].end() == match.start()
        ):
            number = number.removeprefix("-")
        values.append(
            (
                number,
                _unit(unit),
                movement,
                pair or (bound.lastgroup if bound else _trailing(match)),
                _currency(match),
            )
        )
    return values


_YEAR = re.compile(r"(?<![\w$€£¥.,])(?:FY\s*)?(20\d\d)\b(?![.,]\d|\s*%)", re.IGNORECASE)


def _amount_years(statement: str, count: int) -> list[str | None]:
    years = list(_YEAR.finditer(statement))
    if not years:
        return [None] * count
    if len({m[1] for m in years}) == 1:
        return [years[0][1]] * count
    # Pair only alternating year/value or value/year claims. A range followed
    # by several figures does not tell us which amount belongs to which year.
    positions = [
        m.start("number")
        for m in _amount_matches(statement)
        if _currency(m) or m["unit"] or "," in m["number"]
    ]
    if len(years) != count:
        return []
    before = [bisect_left(positions, year.start()) for year in years]
    if before not in (list(range(count)), list(range(1, count + 1))):
        return []
    return [m[1] for m in years]


_TABLE_CODE = re.compile(rf"\b{_CODE}\b", re.IGNORECASE)


def _table_currency(label: str, fallback: str = "") -> str:
    codes = {code.upper() for code in _TABLE_CODE.findall(label)}
    if not codes:
        return fallback
    # Multiple codes cannot identify a single unlabeled amount.
    return "/".join(sorted(codes))


_TABLE_RATE = re.compile(
    rf"(?:\bin\s+|\(\s*)(%|{_RATE_PATTERN})(?=\s*(?:\)|:|$))",
    re.IGNORECASE,
)


def _table_scale(label: str, fallback: str = "") -> str:
    scales = {scale.lower()[:-1] for scale in _TABLE_SCALE.findall(label)}
    scales.update(_unit(rate) for rate in _TABLE_RATE.findall(label))
    return "/".join(sorted(scales)) if scales else fallback


_FORECAST_LABEL = re.compile(
    r"\b(?:forecast(?:ed|s)?|est(?:imate[ds]?)?|project(?:ed|ions?)|guidance|outlook)\b"
    r"|\b(?:FY\s*)?20\d\d\s*(?:[EF]\b|\([EF]\))",
    re.IGNORECASE,
)


_MONTH_DAY = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{1,2}, "
_YEAR_COLUMN = re.compile(
    rf"(?:{_MONTH_DAY})?"
    r"(?:FY\s*)?(20\d\d)(?:A|\s*(?:actual|reported|\((?:actual|reported)\)))?"
    rf"(?:\s*\((?:in\s+)?(?:"
    rf"(?P<rate>%|{_RATE_PATTERN})|(?P<code>{_CODE})|"
    rf"(?:(?P<currency>{_CODE})\s+)?(?P<scale>thousands|millions|billions|trillions)"
    r")\))?",
    re.IGNORECASE,
)


def _column_units(header: re.Match[str] | None) -> tuple[str, str]:
    if not header:
        return "", ""
    currency = (header["currency"] or header["code"] or "").upper()
    scale = (
        _unit(header["rate"])
        if header["rate"]
        else (header["scale"] or "").lower()[:-1]
    )
    return currency, scale


def _matches_column(
    statement: str,
    quote: str,
    year: str | None,
    number: str,
    unit: str,
    bound: str | None,
    currency: str,
) -> bool:
    """Require a matching row and, for dated claims, one explicit year column."""
    column = None
    heading = ""
    table_currency = section_currency = ""
    table_scale = section_scale = ""
    columns = []
    forecasts = set()
    forecast_caption = False
    in_table = False
    for line in quote.splitlines():
        if "|" not in line:
            column = None
            caption = line.strip(" *\t")
            heading = caption[:-1] if caption.endswith(":") else ""
            forecast_caption = bool(_FORECAST_LABEL.search(heading))
            table_currency = section_currency = _table_currency(heading)
            table_scale = section_scale = _table_scale(caption)
            in_table = False
            continue
        row = line.strip().removeprefix("|").removesuffix("|")
        cells = [cell.strip(" *\t") for cell in row.split("|")]
        generic = cells[0].lower() in {
            "",
            "item",
            "metric",
            "year",
            "segment",
            "category",
        }
        parsed = [_YEAR_COLUMN.fullmatch(cell) for cell in cells]
        headers = [m[1] if m else None for m in parsed]
        projected = {
            i for i, cell in enumerate(cells) if i and _FORECAST_LABEL.search(cell)
        }
        if any(headers) and _FORECAST_LABEL.search(cells[0]):
            projected.update(range(1, len(cells)))
        if not in_table or generic or any(headers) or projected:
            forecasts = projected
            columns = []
            if in_table:
                heading = ""
                forecast_caption = False
                table_currency = table_scale = ""
            table_currency = section_currency = _table_currency(
                cells[0], table_currency
            )
            if any(headers) or forecasts:
                table_scale = section_scale = _table_scale(cells[0], table_scale)
            in_table = True
            column = None
            if any(headers) or forecasts:
                if not generic:
                    heading = cells[0]
                columns = [_column_units(m) for m in parsed]
                column = (
                    headers.index(year) if year and headers.count(year) == 1 else None
                )
                continue
        # Section rows within a table replace the preceding measure.
        if cells[0] and len(cells) > 1 and not any(cells[2:]) and _TABLE_SCALE.fullmatch(
            cells[1].strip("() ")
        ):
            heading = cells[0]
            section_currency = _table_currency(heading, table_currency)
            section_scale = _table_scale(cells[1], table_scale)
            continue
        if cells[0] and not any(cells[1:]):
            heading = cells[0]
            section_currency = _table_currency(heading, table_currency)
            section_scale = _table_scale(heading, table_scale)
            continue
        if (
            forecast_caption
            or _FORECAST_LABEL.search(heading)
            or _FORECAST_LABEL.search(cells[0])
        ):
            continue
        if matches_row(statement, cells[0], heading):
            row_currency = _table_currency(cells[0], section_currency)
            row_scale = _table_scale(cells[0], section_scale)
            if columns and len(cells) != len(columns):
                continue
            if year and not column:
                continue
            for index in [column] if column else range(1, len(cells)):
                if index in forecasts:
                    continue
                col_currency, col_scale = columns[index] if columns else ("", "")
                scale = col_scale or row_scale
                if any(
                    _loss_amount(n, cells[0]) == number
                    and not (symbol and unit in _RATE_UNITS)
                    and _compatible_currency(
                        currency, symbol or col_currency or row_currency
                    )
                    and _compatible_bound(bound, cell_bound)
                    and (
                        (u or scale) == unit
                        or (not u and not scale and unit not in _RATE_UNITS)
                    )
                    for n, u, _, cell_bound, symbol in _amounts(
                        cells[index], claim=False
                    )
                ):
                    return True
    return False


_FLAT_CELL = re.compile(
    rf"(?:^|[.\n=])([^.\n=]*?), (?:{_MONTH_DAY})?(20\d\d) = "
    + rf"(?:(?:{_QUALIFIER.pattern})[ \t]*)?"
    + _AMOUNT.pattern,
    re.IGNORECASE,
)
_FLAT_HEADING = re.compile(
    rf"(?:^|(?<=\n)|(?<=\. ))([^\n.=]+?)(?:, (?:{_MONTH_DAY})?20\d\d = \.|:[ \t]*\n)"
)


def _required_heading(label: str) -> bool:
    return bool(
        _FORECAST_LABEL.search(label)
        or _TABLE_CODE.search(label)
        or _table_scale(label)
    )


def missing_table_context(prefix: str, excerpt: str, first_line: str) -> bool:
    """Check the local heading without adding other rows to a citation."""
    if "|" not in first_line and first_line.rstrip(" *\t").endswith(":"):
        # A quoted caption starts a new table unless the quote cut off
        # the beginning of that very caption.
        return _required_heading(prefix.rsplit("\n", 1)[-1])
    if "|" not in excerpt:
        if not _FLAT_CELL.search(excerpt):
            return False
        # A quote may begin inside a label such as "Projected revenue".
        partial = re.split(r"[.\n]", prefix)[-1]
        if _FORECAST_LABEL.search(partial):
            return True
        headings = _FLAT_HEADING.findall(prefix.rsplit("\n\n", 1)[-1])
        return bool(headings and _required_heading(headings[-1]))

    # A new year header starts a new table, even without a blank line.
    def year_header(line: str) -> bool:
        return any(
            _YEAR_COLUMN.fullmatch(cell.strip(" *\t")) or _FORECAST_LABEL.search(cell)
            for cell in line.strip().strip("|").split("|")[1:]
        )

    new_table = year_header(first_line)
    section_seen = False
    for line in reversed(prefix.rstrip(" \t").splitlines()):
        line = line.strip(" *\t")
        if "|" not in line:
            return line.endswith(":") and _required_heading(line)
        if new_table:
            return False
        cells = line.strip("|").split("|")
        if year_header(line):
            if _required_heading(cells[0]) or any(
                _FORECAST_LABEL.search(c)
                or ("(" in c and _YEAR_COLUMN.fullmatch(c.strip(" *\t")))
                for c in cells[1:]
            ):
                return True
            new_table = True
        elif (
            not section_seen
            and cells[0].strip()
            and not any(cell.strip() for cell in cells[1:])
        ):
            # Only the nearest section applies. Still check the table header.
            if _required_heading(cells[0]):
                return True
            section_seen = True
    return False


def _matches_flattened(
    statement: str,
    quote: str,
    year: str | None,
    number: str,
    unit: str,
    bound: str | None,
    currency: str,
) -> bool:
    cells = list(_FLAT_CELL.finditer(quote))
    if not cells:
        return True
    for cell in cells:
        label, period = cell.group(1, 2)
        cell_bound = next((key for key in _QUALIFIER.groupindex if cell[key]), None)
        if not _compatible_bound(bound, cell_bound or _trailing(cell)):
            continue
        if _loss_amount(_signed_number(cell), label) != number or (
            year and year != period
        ):
            continue
        suffix = _unit(cell["unit"] or "")
        if unit in _RATE_UNITS and _currency(cell):
            continue
        if suffix and suffix != unit:
            continue
        block = quote[: cell.start(1)].rsplit("\n\n", 1)[-1]
        headings = _FLAT_HEADING.findall(block)
        heading = headings[-1] if headings else ""
        if _FORECAST_LABEL.search(label) or _FORECAST_LABEL.search(heading):
            continue
        if not suffix:
            # Retrieved scale metadata appears on its own first line.
            first_line = block.partition("\n")[0]
            scale = (
                _table_scale(first_line) if _TABLE_SCALE.fullmatch(first_line) else ""
            )
            # Flattened SEC sections may put the scale in the first dated cell.
            for section in re.finditer(
                rf"([^.=\n]+):, (?:{_MONTH_DAY})?20\d\d = \(In (?:thousands|millions|billions|trillions)\)\.",
                block, re.IGNORECASE,
            ):
                if section[1].strip().rstrip(":") == heading.strip().rstrip(":"):
                    scale = _table_scale(section[0], scale)
            for caption in headings:
                scale = _table_scale(caption, scale)
            if _table_scale(label, scale) != unit:
                continue
        source_currency = _currency(cell) or _table_currency(
            label, _table_currency(heading)
        )
        if _compatible_currency(currency, source_currency) and matches_row(
            statement, label, heading
        ):
            return True
    return False


_CLAUSE = re.compile(r"(?<=[.!?;])\s+|\n+|\s+(?:but|while|whereas)\s+", re.IGNORECASE)
_NEGATED = re.compile(r"\b(?:not(?! only\b)|never)\b|n['’]t\b", re.IGNORECASE)


_PROJECTION = re.compile(
    r"\b(?:forecast(?:s|ed)?|projected|projections?|guidance|outlook|"
    r"expects?|anticipate[sd]?|will)\b|(?<!as )\bexpected\b",
    re.IGNORECASE,
)
_TRAILING_PROJECTION = re.compile(
    r"^[\s,]*(?:\(\s*)?(?:forecast(?:ed)?|projected|expected|guidance)\b",
    re.IGNORECASE,
)


def cropped_qualification(prefix: str, excerpt: str, suffix: str) -> bool:
    """Reject excerpts that drop a qualifier or cut a range in half."""
    window = prefix + excerpt + suffix
    start, end = len(prefix), len(prefix) + len(excerpt)
    matches = list(_AMOUNT.finditer(window))
    for left, right, _, _ in _ranges(window, matches):
        if (start <= left < end) != (start <= right < end):
            return True
    for m in matches:
        if start <= m.start("number") < end:
            if m.start() < start or (m["code"] and m.end("code") > end):
                return True
            if m["unit"] and m.end("unit") > end:
                return True
            tail = _TRAILING.match(window, m.end())
            if tail and tail.end() > end:
                return True
    lead = _contexts(prefix)[-1]
    first = _AMOUNT.search(excerpt)
    if first:
        before = (lead + excerpt[: first.start()]).rstrip(" *")
        original = _leading_bound(before)
        if original and original.start() < len(lead):
            return True
    if "|" not in excerpt and not _FLAT_CELL.search(excerpt):
        if _PROJECTION.search(lead) and _amounts(_contexts(excerpt)[0], claim=True):
            return True
        if (
            not excerpt.endswith((".", "!", "?", ";"))
            and _TRAILING_PROJECTION.match(suffix)
            and _amounts(_contexts(excerpt)[-1], claim=True)
        ):
            return True
    if not _NEGATED.search(lead):
        return False
    return bool(_amounts(_CLAUSE.split(excerpt)[0], claim=True))


_COMPARISON = re.compile(
    # Without a comma, "$80 million below forecast" describes a difference.
    r"(?:,?\s+(?:versus|against|compared (?:with|to))|,\s+(?:short of|below|above))\s+",
    re.IGNORECASE,
)


def _forecast_comparison(text: str) -> list[str]:
    """Separate an actual from an explicitly contrasted forecast."""
    link = _COMPARISON.search(text)
    if not link:
        return [text]
    left, right = text[: link.start()], text[link.end() :]
    if not _amounts(left, claim=True) or not _amounts(right, claim=True):
        return [text]
    if _PROJECTION.search(right) and not _PROJECTION.search(left):
        # A comparison such as "revenue ... against guidance of ..." shares
        # its subject. Keep the original label without copying either value.
        if re.match(
            r"(?:a |the )?(?:forecast|guidance|projection) of\b", right, re.IGNORECASE
        ) or re.match(r"(?:the )?(?:projected )?[$€£¥₹\d]", right, re.IGNORECASE):
            subject = re.match(
                r"(.+?)\s+(?:was|were|reached|totaled)\b", left, re.IGNORECASE
            )
            if subject and not _AMOUNT.search(subject[1]):
                right = f"{subject[1]} {right}"
        return [left, right]
    if _PROJECTION.search(left) and re.search(
        r"\b(?:actual|reported)\b", right, re.IGNORECASE
    ):
        return [left, right]
    return [text]


def _contexts(text: str) -> list[str]:
    if "|" in text or _FLAT_CELL.search(text):
        return [text]
    parts = []
    for sentence in _CLAUSE.split(text):
        start = 0
        for link in re.finditer(r"\s+and\s+", sentence, re.IGNORECASE):
            # Preserve compound labels such as research and development.
            if re.search(
                r"\bbetween\s+[^,;]+$", sentence[start : link.start()], re.IGNORECASE
            ):
                continue
            if _amounts(sentence[start : link.start()], claim=True):
                parts.extend(_forecast_comparison(sentence[start : link.start()]))
                start = link.end()
        parts.extend(_forecast_comparison(sentence[start:]))
    return parts


def supports_figures(statement: str, quotes: list[str]) -> bool:
    if len(quotes) == 1 and "|" in quotes[0]:
        checked = verified_product_sales(statement, quotes[0])
        if checked is not None:
            return checked
    figures = _amounts(statement, claim=True)
    if not figures:
        return True
    parts = _contexts(statement)
    sources = [part for quote in quotes for part in _contexts(quote)]
    years = set(_YEAR.findall(statement))
    if len(years) == 1:
        year = next(iter(years))
        parts = [part if _YEAR.search(part) else f"FY{year} {part}" for part in parts]
    elif len(years) > 1 and not _amount_years(statement, len(figures)):
        return False
    return all(_supports_clause(part, sources) for part in parts)


def _supports_clause(statement: str, quotes: list[str]) -> bool:
    """Check reported amounts against their own inline excerpts, never neighbors."""
    figures = _amounts(statement, claim=True)
    if not figures:
        return True
    years = _amount_years(statement, len(figures))
    if not years:
        return False
    for (number, unit, movement, bound, currency), year in zip(
        figures, years, strict=True
    ):
        for quote in quotes:
            if bool(_NEGATED.search(statement)) != bool(_NEGATED.search(quote)):
                continue
            if "|" not in quote and not _FLAT_CELL.search(quote):
                if bool(_PROJECTION.search(statement)) != bool(
                    _PROJECTION.search(quote)
                ):
                    continue
                if not compatible_subjects(statement, quote):
                    continue
                if year and _YEAR.search(quote) and year not in _YEAR.findall(quote):
                    continue
            amounts = {
                (n, u)
                for n, u, direction, source_bound, symbol in _amounts(
                    quote, claim=False
                )
                if _compatible_currency(currency, symbol)
                and _compatible_bound(bound, source_bound)
                and (not movement or not direction or movement == direction)
            }
            # A loss row may display unsigned magnitudes. The row checks below
            # resolve the sign from the actual label, never a neighboring cell.
            numbers = {number}
            if "|" in quote or _FLAT_CELL.search(quote):
                numbers.add(number.removeprefix("-"))
            if not any(
                (n, unit) in amounts
                or (("|" in quote or _FLAT_CELL.search(quote)) and (n, "") in amounts)
                for n in numbers
            ):
                continue
            if not _matches_flattened(
                statement, quote, year, number, unit, bound, currency
            ):
                continue
            if "|" in quote and not _matches_column(
                statement, quote, year, number, unit, bound, currency
            ):
                continue
            if re.search(r"\brevenues?\b", statement, re.IGNORECASE):
                if not re.search(
                    r"(?<!cost of )\b(?:revenues?|sales)\b", quote, re.IGNORECASE
                ):
                    continue
                if year and year not in quote:
                    continue
            break
        else:
            return False
    return True


def scaled_quote(section: str | None, quote: str) -> str:
    scale = re.search(
        r"(?:^| · )(In (?:thousands|millions|billions|trillions))$", section or ""
    )
    return f"{scale[1]}\n{quote}" if scale else quote


def copied_table_row(statement: str, source: str) -> bool:
    """An unchanged complete row can be quoted without guessing column bindings."""
    row = statement.strip()
    if not source.startswith("|") or _FORECAST_LABEL.search(source):
        return False
    # Claim.render places the marker immediately before the last pipe.
    row = re.sub(r" +\|$", " |", row)
    if not row.startswith("|") or not row.endswith("|") or source.count(row) != 1:
        return False
    before, _, after = source.partition(row)
    return (not before or before.rstrip().endswith("|")) and (
        not after or after.lstrip().startswith("|")
    )


def unsupported_markers(
    text: str,
    snippets: dict[str, str],
    *,
    originals: dict[str, str] | None = None,
) -> set[str]:
    unsupported = set()
    for part in re.split(r"\n+|" + CLAIM_BREAK, join_suffix_wraps(text)):
        labels = inline_markers(part)
        quotes = [snippets[label] for label in labels if label in snippets]
        statement = _MARKER.sub("", part)
        if (
            len(labels) == 1
            and quotes
            and " — " in statement
            and quotes[0].startswith("|")
        ):
            owner = originals.get(next(iter(labels))) if originals else quotes[0]
            if re.search(r" — (?:[A-Z][a-z]{2} \d{1,2}, )?20\d\d: ", statement):
                if (
                    owner != quotes[0]
                    or statement.strip() not in dated_rows(owner).values()
                ):
                    unsupported.update(labels)
                continue
        if quotes and not supports_figures(statement, quotes):
            if len(labels) == 1 and originals and "|" in statement:
                owner = originals.get(next(iter(labels)), "")
                row = re.sub(r" +\|$", " |", statement.strip())
                if row in quotes[0] and copied_table_row(row, owner):
                    continue
            # A filing can state two amounts followed by two years. No inference
            # about their pairing is needed to reproduce the entire sentence.
            sentence = re.sub(r" +([.!?])$", r"\1", statement.strip())
            if (
                len(labels) == 1
                and len(set(_YEAR.findall(sentence))) > 1
                and sentence.endswith(".")
                and "|" not in sentence
            ):
                label = next(iter(labels))
                source = (
                    originals.get(label, "") if originals is not None else quotes[0]
                )
                if (
                    sentence
                    in [s.removeprefix("• ") for s in re.split(QUOTE_BREAK, source)]
                    and sentence in quotes[0]
                ):
                    continue
            unsupported.update(labels)
    return unsupported


# Only an explicitly labelled subtraction of two cited consecutive-year totals
# can stand without its own filing marker. All other claims use the normal checks.
_MONEY = r"\$(\d{1,3}(?:,\d{3})*|\d{1,15}) (thousand|million|billion|trillion)"
_TOTAL = re.compile(
    r"Total Revenue \((20\d\d)\): " + _MONEY + r" ((?:\[\^\d+\])+)", re.IGNORECASE
)
_DIFFERENCE = re.compile(
    r"Increase: "
    + _MONEY
    + r" [-−] "
    + _MONEY
    + r" = "
    + _MONEY
    + r" \(Calculated\)\.?",
    re.IGNORECASE,
)
_CALC_INTRO = re.compile(
    r"(?:According to|Based on) the (\w+) FY(20\d\d) annual report, the calculation for the increase "
    r"in total revenue from (20\d\d) to (20\d\d) is as follows:",
    re.IGNORECASE,
)


def _checked_calculation(text: str, sources: dict[str, str]) -> str:
    """Remove only verified arithmetic and its heading from marker checks."""
    lines = text.splitlines()
    clean = [
        line.strip().removeprefix("- ").removeprefix("* ").replace("**", "").strip()
        for line in lines
    ]
    for i, line in enumerate(clean):
        equation = _DIFFERENCE.fullmatch(line)
        if not equation or i < 2:
            continue
        latest = _TOTAL.fullmatch(clean[i - 2])
        prior = _TOTAL.fullmatch(clean[i - 1])
        if not latest or not prior or int(latest[1]) != int(prior[1]) + 1:
            continue
        issuers = {sources.get(label) for label in inline_markers(latest[4] + prior[4])}
        if len(issuers) != 1 or None in issuers:
            continue
        a, unit, b, other_unit, result, result_unit = equation.groups()
        if not (latest[3] == prior[3] == unit == other_unit == result_unit):
            continue
        if (a, b) != (latest[2], prior[2]) or max(map(len, (a, b, result))) > 20:
            continue
        x, y, difference = (int(s.replace(",", "")) for s in (a, b, result))
        if x <= y or x - y != difference:
            continue
        lines[i] = ""
        j = i - 3
        while j >= 0 and not clean[j]:
            j -= 1
        intro = _CALC_INTRO.fullmatch(clean[j]) if j >= 0 else None
        if (
            intro
            and covered_tickers(intro[1]) == issuers
            and (intro[2] == intro[4] == latest[1] and intro[3] == prior[1])
        ):
            lines[j] = ""
    return "\n".join(lines)


_CAUSE = re.compile(
    r"\b(?:caused|led to|resulted (?:in|from)|due to|driven by|attributable to|"
    r"thanks to|responsible for|brought about|translated into|directly caused|"
    r"(?:raised|lifted|boosted|improved|increased) (?:operating |gross |net )?(?:profitability|profits?|earnings|margins?)|"
    r"drove|because of|contributed to|(?:improved|boosted|expanded|increased) "
    r"(?:\w+ ){0,2}margins?)\b",
    re.IGNORECASE,
)
_ADVICE = re.compile(
    r"\b(?:you should|we recommend|i recommend|i advise you to) "
    r"(?:buy|sell|hold|short|invest)\w*\b|"
    r"^(?:buy|sell|hold|short) (?:shares of |stock in )?\w+ (?:now|today)\b",
    re.IGNORECASE,
)


_CAUSAL_GAP = re.compile(
    r"^(?:(?:I cannot|(?:the )?(?:retrieved )?(?:excerpts|passages|filings) (?:do not|cannot)) "
    r"(?:establish|confirm|verify|prove|determine) (?:whether|that|if)|"
    r"there is (?:no direct|insufficient) evidence that) [^,;]+$",
    re.IGNORECASE,
)


def is_causal_gap(statement: str) -> bool:
    # A disclaimer cannot cover a second assertion later in the sentence.
    return bool(
        _CAUSAL_GAP.fullmatch(statement)
        and not re.search(
            r"\b(?:but|yet|although|however|nevertheless|whereas|despite|though)\b|[—:]",
            statement,
            re.IGNORECASE,
        )
        and len(_CAUSE.findall(statement)) <= 1
    )


def _sentences(text: str) -> set[str]:
    return {
        " ".join(sentence.strip(' •-*".“”').split()).casefold()
        for sentence in re.split(QUOTE_BREAK, join_suffix_wraps(text))
    }


def _quotes_statement(
    statement: str, citation: CitationItem, passages: dict[uuid.UUID, RetrievedPassage]
) -> bool:
    sentences = _sentences(statement)
    return sentences <= _sentences(citation.snippet) and sentences <= _sentences(
        passages[citation.chunk_id].text
    )


def _feedback_markers(labels: set[str]) -> str:
    return " ".join(sorted(labels, key=lambda label: int(label[2:-1]))[:5])


def evidence_errors(
    answer: GroundedAnswer,
    verified: list[CitationItem],
    requires_evidence: bool,
    passages: dict[uuid.UUID, RetrievedPassage],
    correction_hints: list[str],
) -> list[str]:
    errors = []
    if not answer.answer.strip():
        errors.append("An answer cannot be blank.")
    if any(_ADVICE.search(q) for q in answer.suggested_followups):
        errors.append("Trading recommendations are outside the permitted scope.")
    sources = {c.citation_label: c.ticker.upper() for c in verified}
    if "[^" in _MARKER.sub("", answer.answer):
        errors.append(MALFORMED_MARKER)
    for label in sorted(set(_MARKER.findall(answer.answer)) - sources.keys()):
        errors.append(
            f"In-text citation marker {label} has no valid matching citation item."
        )

    refusal = not answer.has_sufficient_evidence or bool(answer.refusal_reason)
    if _FILING_ABSENCE.search(answer.answer.replace("**", "")):
        errors.append("Limit missing evidence claims to the retrieved passages.")
    if requires_evidence and not refusal and not sources:
        errors.append(NO_SOURCE_ERROR)

    # Only exact recomputations bound to all whole input tables qualify.
    figure_text = answer.answer
    if any(line.startswith("Calculated ") for line in figure_text.splitlines()):
        tables = {c.citation_label: c.chunk_id for c in verified
                  if c.snippet == passages[c.chunk_id].text and passages[c.chunk_id].is_table}
        approved = {(c.text, frozenset(c.sources)) for c in calculations(list(passages.values()))}
        remaining = []
        for line in figure_text.splitlines():
            if not re.match(r"Calculated [A-Z]{2,6} ", line):
                remaining.append(line)
                continue
            refs = inline_markers(line)
            text = _MARKER.sub("", line).strip()
            if not refs or not refs <= tables.keys() or (
                text, frozenset(tables[label] for label in refs)
            ) not in approved:
                errors.append(FIGURE_ERROR)
                correction_hints.append("Copy the calculated line exactly with its listed table sources.")
        figure_text = "\n".join(remaining)

    unsupported = unsupported_markers(
        figure_text,
        {c.citation_label: scaled_quote(c.section, c.snippet) for c in verified},
        originals={c.citation_label: passages[c.chunk_id].text for c in verified},
    )
    if unsupported:
        # The claim can also contain undefined markers. Name only verified sources.
        markers = _feedback_markers(unsupported & sources.keys())
        correction_hints.append(
            f"Recheck figures cited with {markers}. Match each amount, sign, unit, measure "
            "and year to the cited excerpt or omit the unsupported figure."
        )
        errors.append(FIGURE_ERROR)

    # A non-claim lead-in can introduce figures on the following lines.
    # Keep the issuer requirement on each of those figures.
    list_issuers: set[str] = set()
    awaiting_figure = False
    inline_hints: list[str] = []
    causal_markers: set[str] = set()
    claims = _checked_calculation(answer.answer, sources)
    for part in re.split(r"\n+|" + CLAIM_BREAK, join_suffix_wraps(claims)):
        statement = _MARKER.sub("", part).strip()
        plain = claim_text(statement)
        labels = inline_markers(part) & sources.keys()
        if _ADVICE.search(plain):
            errors.append("Trading recommendations are outside the permitted scope.")
        if (
            requires_evidence
            and _CAUSE.search(plain)
            and not is_causal_gap(plain)
            # A model-selected substring can omit a negation in the original.
            and not any(
                _quotes_statement(plain, c, passages)
                for c in verified
                if c.citation_label in labels
            )
        ):
            errors.append(CAUSE_ERROR)
            causal_markers.update(labels)
        issuers = covered_tickers(plain)
        # A first-person licensing disclosure names the partner, not the filer.
        # Only the complete quoted statement can identify its source by citation.
        licensing = len(issuers) == 1 and licensing_counterparty(plain)
        if licensing and len(labels) == 1:
            owner = sources[next(iter(labels))]
            if owner not in issuers and any(
                _quotes_statement(plain, c, passages)
                for c in verified
                if c.citation_label in labels
            ):
                issuers = {owner}
        if len(issuers) > 1:
            reporter = terminal_partner_reporter(plain)
            # A partner's filing is unnecessary only for a complete statement
            # quoted from the sole reporting issuer, never a cropped substring.
            if reporter and any(
                _quotes_statement(plain, c, passages)
                for c in verified
                if c.citation_label in labels and c.ticker.upper() == reporter
            ):
                issuers = {reporter}
        if (
            issuers
            and re.fullmatch(
                r"(?:In fiscal (?:year )?20\d\d, )?\w+ reported the following "
                r"(?:net sales|sales|revenue)(?: for (?:its )?[a-z ]+ categories)?:",
                statement,
                re.IGNORECASE,
            )
            and not _FIGURE.search(statement)
        ):
            if awaiting_figure:
                errors.append("A filing list lacks a cited figure.")
            list_issuers = issuers
            awaiting_figure = True
            continue
        if (
            list_issuers
            and not awaiting_figure
            and not statement.startswith(("- ", "* ", "• ", "|"))
        ):
            list_issuers = set()
        if list_issuers and _FIGURE.search(statement):
            issuers |= list_issuers
            awaiting_figure = False
        if (
            requires_evidence
            and "=" in statement
            and _FIGURE.search(statement)
            and ("calculated" in statement.lower() or "increase:" in statement.lower())
        ):
            errors.append("Unverified revenue calculation.")
            break
        if not licensing and not _needs_marker(
            plain, issuers, filing=requires_evidence, refusal=refusal
        ):
            continue
        cited = {sources[label] for label in labels}
        if not cited or not issuers.issubset(cited):
            if INLINE_ERROR not in errors:
                errors.append(INLINE_ERROR)
            # One retry must address multiple claims without repeating the same advice.
            if len(inline_hints) >= 5:
                continue
            if cited:
                # Only validated labels and known issuer codes can enter retry guidance.
                markers = _feedback_markers(labels)
                missing = ", ".join(sorted(issuers - cited))
                hint = (
                    f"On the claim citing {markers}, add supporting filing evidence for {missing} "
                    "beside that issuer or omit the unsupported claim."
                )
            elif "[^" not in part:
                # Existing but rejected markers already get source-specific guidance.
                location = "claim"
                if "|" in statement:
                    location = "table row"
                elif statement.startswith(("- ", "* ", "• ")):
                    location = "list item"
                target = " for " + ", ".join(sorted(issuers)) if issuers else ""
                hint = (
                    f"Place a supporting inline marker on the uncited {location}{target} "
                    "or omit the unsupported claim."
                )
            else:
                continue
            if hint not in inline_hints:
                inline_hints.append(hint)
    correction_hints.extend(inline_hints)
    if causal_markers:
        correction_hints.append(
            f"For causal claims cited with {_feedback_markers(causal_markers)}, "
            "quote the complete filing sentence verbatim, preserving qualifications and negation, "
            "or omit the causal link."
        )
    if awaiting_figure:
        errors.append("A filing list lacks a cited figure.")
    return errors
