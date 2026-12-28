"""Recover independent source statements only, then require full validation."""

import re

from app.assistant.schemas import GroundedAnswer
from app.grounding.evidence import inline_markers
from app.grounding.validator import GroundingValidator
from app.issuers import QUOTE_BREAK, covered_tickers
from app.retrieval.models import RetrievedPassage


def recover_claims(
    answer: GroundedAnswer,
    passages: list[RetrievedPassage],
    validator: GroundingValidator,
    question: str,
) -> GroundedAnswer | None:
    lines = answer.answer.splitlines()
    if answer.refusal_reason or not 2 <= len(lines) <= 64:
        return None
    sources = {p.chunk_id: p for p in passages}
    requested = covered_tickers(question)
    eligible = []
    used = set()
    for line in lines:
        labels = inline_markers(line)
        items = [c for c in answer.citations if c.citation_label in labels]
        if (
            not labels
            or len(items) != len(labels)
            or any(c.chunk_id not in sources for c in items)
        ):
            continue
        if requested and any(c.ticker.upper() not in requested for c in items):
            continue
        # Free-form interpretations, pronouns and running totals can depend on a discarded premise.
        if not line.startswith("Calculated "):
            if len(items) != 1:
                continue
            c = items[0]
            plain = line.replace(" " + c.citation_label, "").strip()
            if not (
                plain == c.snippet.strip()
                and plain in re.split(QUOTE_BREAK, sources[c.chunk_id].text)
                and covered_tickers(plain) == {c.ticker.upper()}
                and plain.endswith(".")
                and not re.search(
                    r"\b(?:therefore|consequently|thus|this|these|those|hence|above|latter|former|implies|suggests)\b",
                    plain,
                    re.IGNORECASE,
                )
            ):
                continue
        candidate = GroundedAnswer(
            answer=line, citations=items, has_sufficient_evidence=False
        )
        check = validator.validate(
            candidate, passages, requires_evidence=True, phase="draft"
        )
        if check.is_valid and check.verified_citations:
            eligible.append(line)
            used.update(labels)
    if not eligible or len(eligible) == len(lines):
        return None
    subset = GroundedAnswer(
        answer="\n".join(eligible),
        citations=[c for c in answer.citations if c.citation_label in used],
        has_sufficient_evidence=False,
    )
    # Dropping an entire issuer can silently reverse a cross-company comparison.
    if {c.ticker for c in subset.citations} != {c.ticker for c in answer.citations}:
        return None
    check = validator.validate(subset, passages, requires_evidence=True, phase="draft")
    return subset if check.is_valid and check.verified_citations else None
