"""Conservative tests for comparing the language of two cited warnings."""

import itertools
import re

from app.assistant.schemas import CitationItem


def wording_change(early: str, late: str) -> str:
    def tokens(s: str) -> set[str]:
        return set(re.findall(r"[a-z]{4,}", s.lower())) - {
            "that",
            "this",
            "have",
            "from",
            "with",
            "could",
            "would",
            "were",
            "been",
            "their",
            "they",
            "also",
            "into",
        }

    a, b = tokens(early), tokens(late)
    if not a or not b or not a & b:
        return "insufficient"
    if " ".join(early.split()) == " ".join(late.split()):
        return "identical"
    if re.search(
        r"\b(?:not|never|without|no longer|unlikely)\b", early + " " + late, re.IGNORECASE
    ):
        return "insufficient"
    if len(a & b) < 2 or len(a & b) * 2 < min(len(a), len(b)):
        return "insufficient"
    severity = r"\b(?:severely?|material(?:ly)?|substantial(?:ly)?|significant(?:ly)?|critical|serious(?:ly)?|disrupt(?:ion|ions)?)\b"
    earlier, later = [bool(re.search(severity, s, re.IGNORECASE)) for s in (early, late)]
    if earlier != later:
        return "stronger" if later else "weaker"
    if a < b:
        return "expanded"
    if a > b:
        return "narrowed"
    return "similar" if len(a & b) * 2 >= max(len(a), len(b)) else "insufficient"


def paired_warning(claim: str, items: list[CitationItem]) -> bool:
    if len({c.ticker for c in items}) != 1 or len({c.fiscal_year for c in items}) < 2:
        return False
    ordered = sorted(items, key=lambda c: c.fiscal_year)
    if len(ordered) != len({c.fiscal_year for c in items}):
        return False
    kinds = {wording_change(a.snippet, b.snippet) for a, b in itertools.pairwise(ordered)}
    if "insufficient" in kinds:
        return False
    if re.search(
        r"\b(?:more urgent|stronger|strengthened|increased urgency|intensified|heightened|escalated)\b",
        claim,
        re.IGNORECASE,
    ):
        return "stronger" in kinds and kinds <= {"stronger", "identical"}
    if re.search(r"\b(?:less urgent|weaker|softened|decreased urgency)\b", claim, re.IGNORECASE):
        return "weaker" in kinds and kinds <= {"weaker", "identical"}
    if re.search(
        r"\b(?:newly|first time|introduced|removed|eliminated)\b", claim, re.IGNORECASE
    ):
        return False
    for term in (
        "stock price",
        "lead times",
        "delivery schedules",
        "export controls",
        "shortages",
        "manufacturing yields",
        "price increases",
        "water supply",
    ):
        if term in claim.lower() and any(term not in c.snippet.lower() for c in items):
            return False
    return not kinds & {"stronger", "weaker"}
