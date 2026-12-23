"""Conservative checks for explicit multi-issuer comparisons."""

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


def comparison_gaps(question: str, answer: GroundedAnswer) -> list[str]:
    from app.grounding.evidence import inline_markers

    issuers = covered_tickers(question)
    if len(issuers) < 2 or not answer.citations:
        return []
    topics = {
        name: pattern for name, pattern in _TOPICS.items() if pattern.search(question)
    }
    by_label = {c.citation_label: c for c in answer.citations}
    covered = {issuer: set() for issuer in issuers}
    for part in re.split(r"\n+|(?<=[.!?;])(?![ \t]+\[\^)[ \t]+", answer.answer):
        for marker in inline_markers(part):
            citation = by_label.get(marker)
            if not citation or citation.ticker.upper() not in issuers:
                continue
            seen = covered[citation.ticker.upper()]
            seen.add("filing evidence")
            for name, pattern in topics.items():
                if pattern.search(part) and pattern.search(citation.snippet):
                    seen.add(name)
    required = set(topics) or {"filing evidence"}
    return [
        f"{issuer} ({', '.join(sorted(required - covered[issuer]))})"
        for issuer in sorted(issuers)
        if required - covered[issuer]
    ]
