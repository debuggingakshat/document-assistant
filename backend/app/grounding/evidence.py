"""Structural checks for inline filing evidence and covered issuers."""

import re

from app.assistant.schemas import CitationItem, GroundedAnswer

_ISSUERS = {
    "AAPL": re.compile(r"\b(?:apple|aapl)\b", re.IGNORECASE),
    "AMZN": re.compile(r"\b(?:amazon|amzn)\b", re.IGNORECASE),
    "GOOGL": re.compile(r"\b(?:alphabet|google|googl?)\b", re.IGNORECASE),
    "MSFT": re.compile(r"\b(?:microsoft|msft)\b", re.IGNORECASE),
    "NVDA": re.compile(r"\b(?:nvidia|nvda)\b", re.IGNORECASE),
}
_MARKER = re.compile(r"\[\^[1-9][0-9]{0,9}\]")
_FIGURE = re.compile(
    r"[$€£¥]\s*\d|\d,\d{3}\b|\d\s*(?:%|(?:million|billion|trillion|bps)\b)",
    re.IGNORECASE,
)
_REPORTED = re.compile(
    r"\b(?:reported|earned|generated|grew|increased|decreased|declined|rose|fell|"
    r"expanded|reached|recorded|spent|paid|sold|repurchased|launched|acquired|"
    r"makes|operates|manufactures|announced|disclosed|sells|owns|produces|develops|derives)\b",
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


def covered_tickers(text: str) -> set[str]:
    return {ticker for ticker, pattern in _ISSUERS.items() if pattern.search(text)}


def valid_label(label: str) -> bool:
    # The database stores citation_index as a signed PostgreSQL integer.
    return bool(_MARKER.fullmatch(label)) and int(label[2:-1]) <= 2_147_483_647


def inline_markers(text: str) -> set[str]:
    # A Markdown footnote definition is not a reference in the answer body.
    return {
        m.group() for m in _MARKER.finditer(text) if not text.startswith(":", m.end())
    }


def _needs_marker(text: str, issuers: set[str], *, filing: bool, refusal: bool) -> bool:
    """Identify likely issuer assertions without treating every example as a filing."""
    figure = bool(_FIGURE.search(text))
    metric = bool(_METRIC.search(text))
    reported = bool(_REPORTED.search(text))

    if refusal and not figure and _NO_EVIDENCE.search(text):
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


_AMOUNT = re.compile(
    r"(?<![\d.,])(?P<currency>[$€£¥])?\s*(?P<number>\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?:\s*(?P<unit>%|(?:million|billion|trillion|bps|[mbt])\b))?",
    re.IGNORECASE,
)
_SCALE = {"m": "million", "b": "billion", "t": "trillion"}


def _amounts(text: str, *, claim: bool) -> set[tuple[str, str]]:
    values = set()
    table_unit = re.search(r"\bin (millions|billions|trillions)\b", text.lower())
    for match in _AMOUNT.finditer(text):
        number = match["number"]
        unit = (match["unit"] or "").lower()
        if claim and not (match["currency"] or unit or "," in number):
            continue
        if not unit and table_unit:
            unit = table_unit[1][:-1]
        values.add((number.replace(",", ""), _SCALE.get(unit, unit)))
    return values


def _matches_column(quote: str, year: str, number: str) -> bool:
    """For Markdown tables with a year header, check the corresponding column."""
    column = None
    for line in quote.splitlines():
        if "|" not in line:
            continue
        cells = [cell.strip(" *") for cell in line.strip("|").split("|")]
        if year in cells:
            column = cells.index(year)
        elif (
            column is not None
            and column < len(cells)
            and any(n == number for n, _ in _amounts(cells[column], claim=False))
        ):
            return True
    return column is None


def supports_figures(statement: str, quotes: list[str]) -> bool:
    """Check reported amounts against their own inline excerpts, never neighbors."""
    for number, unit in _amounts(statement, claim=True):
        for quote in quotes:
            amounts = _amounts(quote, claim=False)
            if (number, unit) not in amounts and not (
                unit not in {"%", "bps"} and "|" in quote and (number, "") in amounts
            ):
                continue
            cells = re.findall(r", (20\d\d) = [\$ ]*([\d,]+(?:\.\d+)?)", quote)
            years = re.findall(r"(?:FY|\b)(20\d\d)\b", statement, re.IGNORECASE)
            if (
                cells
                and unit != "%"
                and not any(
                    value.replace(",", "") == number and (not years or year in years)
                    for year, value in cells
                )
            ):
                continue
            if re.search(r"\brevenues?\b", statement, re.IGNORECASE):
                if not re.search(
                    r"(?<!cost of )\b(?:revenues?|sales)\b", quote, re.IGNORECASE
                ):
                    continue
                if years and not any(year in quote for year in years):
                    continue
                if len(years) == 1 and not _matches_column(quote, years[0], number):
                    continue
            break
        else:
            return False
    return True


def scaled_quote(section: str | None, quote: str) -> str:
    scale = re.search(r"(?:^| · )(In (?:millions|billions|trillions))$", section or "")
    return f"{scale[1]}\n{quote}" if scale else quote


def unsupported_markers(text: str, snippets: dict[str, str]) -> set[str]:
    unsupported = set()
    for part in re.split(r"\n+|(?<=[.!?;])(?![ \t]+\[\^)[ \t]+", text):
        labels = inline_markers(part)
        quotes = [snippets[label] for label in labels if label in snippets]
        if quotes and not supports_figures(_MARKER.sub("", part), quotes):
            unsupported.update(labels)
    return unsupported


def evidence_errors(
    answer: GroundedAnswer, verified: list[CitationItem], requires_evidence: bool
) -> list[str]:
    errors = []
    sources = {c.citation_label: c.ticker.upper() for c in verified}
    if "[^" in _MARKER.sub("", answer.answer):
        errors.append("Malformed citation marker.")
    for label in sorted(set(_MARKER.findall(answer.answer)) - sources.keys()):
        errors.append(
            f"In-text citation marker {label} has no valid matching citation item."
        )

    refusal = not answer.has_sufficient_evidence or bool(answer.refusal_reason)
    if requires_evidence and not refusal and not sources:
        errors.append("A filing answer requires at least one verified citation.")

    if unsupported_markers(
        answer.answer,
        {c.citation_label: scaled_quote(c.section, c.snippet) for c in verified},
    ):
        errors.append("A reported figure lacks support in its cited excerpt.")

    # A non-claim lead-in can introduce figures on the following lines.
    # Keep the issuer requirement on each of those figures.
    list_issuers: set[str] = set()
    awaiting_figure = False
    # Keep conceptual sentences independent of issuer statements in mixed answers.
    for part in re.split(r"\n+|(?<=[.!?;])(?![ \t]+\[\^)[ \t]+", answer.answer):
        statement = _MARKER.sub("", part).strip()
        issuers = covered_tickers(statement)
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
        if not _needs_marker(
            statement, issuers, filing=requires_evidence, refusal=refusal
        ):
            continue
        cited = {sources[label] for label in inline_markers(part) if label in sources}
        if not cited or not issuers.issubset(cited):
            errors.append("A filing claim lacks a matching inline issuer citation.")
            break
    if awaiting_figure:
        errors.append("A filing list lacks a cited figure.")
    return errors
