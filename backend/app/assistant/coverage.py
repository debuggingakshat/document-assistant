"""Conservative checks for explicit filing comparisons."""

import re

from app.assistant.schemas import GroundedAnswer
from app.issuers import covered_tickers

_TOPICS = {
    "capital expenditures": re.compile(
        r"\b(?:capex|capital (?:expenditures?|spending)|(?:additions to|purchases of) "
        r"property,? (?:plant,? )?and equipment)\b",
        re.IGNORECASE,
    ),
    "purchase commitments": re.compile(
        r"\b(?:(?:purchase|capacity|supply) (?:commitments?|obligations?)|"
        r"committed .{0,60}for (?:the )?construction)\b",
        re.IGNORECASE,
    ),
}


_LANGUAGE = re.compile(r"\b(?:wording|language|tone|warnings?)\b", re.IGNORECASE)
_CHANGE = re.compile(
    r"\b(?:more urgent|less urgent|stronger|weaker|strengthened|softened|"
    r"intensified|heightened|escalated|unchanged|remained (?:similar|consistent|stable)|"
    r"no (?:material |meaningful )?change|(?:increased|decreased) urgency)\b",
    re.IGNORECASE,
)


def asks_about_urgency(question: str) -> bool:
    return bool(
        _LANGUAGE.search(question)
        and re.search(r"\b(?:urgency|urgent)\b", question, re.IGNORECASE)
        and re.search(
            r"\b(?:over time|chang\w*|became|become|earlier|later|since|from .{0,20} to)\b",
            question,
            re.IGNORECASE,
        )
    )


def comparison_gaps(question: str, answer: GroundedAnswer) -> list[str]:
    from app.grounding.evidence import inline_markers

    issuers = covered_tickers(question)
    urgency = asks_about_urgency(question)
    if (len(issuers) < 2 and not urgency) or not answer.citations:
        return []
    topics = {
        name: pattern for name, pattern in _TOPICS.items() if pattern.search(question)
    }
    by_label = {c.citation_label: c for c in answer.citations}
    covered = {issuer: set() for issuer in issuers}
    years = {issuer: set() for issuer in issuers}
    for part in re.split(r"\n+|(?<=[.!?;])(?![ \t]+\[\^)[ \t]+", answer.answer):
        local_years = {}
        for marker in inline_markers(part):
            citation = by_label.get(marker)
            if not citation or citation.ticker.upper() not in issuers:
                continue
            issuer = citation.ticker.upper()
            if urgency:
                years[issuer].add(citation.fiscal_year)
                local_years.setdefault(issuer, set()).add(citation.fiscal_year)
            seen = covered[issuer]
            seen.add("filing evidence")
            for name, pattern in topics.items():
                if pattern.search(part) and pattern.search(citation.snippet):
                    seen.add(name)
        if (
            urgency
            and "?" not in part
            and not re.search(
                r"\b(?:whether|unclear|cannot|inconclusive)\b", part, re.IGNORECASE
            )
            and _LANGUAGE.search(part)
            and _CHANGE.search(part)
        ):
            named = covered_tickers(part)
            for issuer, periods in local_years.items():
                if len(periods) >= 2 and (not named or issuer in named):
                    covered[issuer].add("urgency comparison")
    required = set(topics)
    if urgency:
        required.update({"two filing years", "urgency comparison"})
        for issuer, periods in years.items():
            if len(periods) >= 2:
                covered[issuer].add("two filing years")
    elif not required:
        required.add("filing evidence")
    return [
        f"{issuer} ({', '.join(sorted(required - covered[issuer]))})"
        for issuer in sorted(issuers)
        if required - covered[issuer]
    ]
