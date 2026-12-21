"""Grounding enforcement validator verifying citations against retrieved passages."""

import logging
import re
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.assistant.schemas import CitationItem, GroundedAnswer
from app.grounding.evidence import evidence_errors, inline_markers, valid_label
from app.retrieval.models import RetrievedPassage

logger = logging.getLogger(__name__)


@dataclass
class ValidationResult:
    """Outcome of grounding validation on a GroundedAnswer."""

    is_valid: bool
    verified_citations: list[CitationItem] = field(default_factory=list)
    invalid_citations: list[CitationItem] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    sanitized_answer: str = ""


def _contains_quote(text: str, snippet: str) -> bool:
    """Match a contiguous quote in the cited chunk, preserving financial notation."""
    quote = " ".join(snippet.split())
    if not any(char.isalnum() for char in quote):
        return False
    source = " ".join(text.split())

    # A substring can drop a negative sign or turn $201,183 into $201.
    pattern = re.escape(quote)
    if quote[0].isalnum():
        pattern = r"(?<!\w)" + pattern
    if quote[-1].isalnum():
        pattern += r"(?!\w)"
    if quote[0].isdigit() or quote[0] in "$€£¥":
        pattern = r"(?<![+−(\-])(?<![+−(\-] )(?<!\d[.,])" + pattern
    if quote[0].isdigit():
        pattern = r"(?<![$€£¥])(?<![$€£¥] )" + pattern
    if quote[-1].isdigit():
        pattern += r"(?![.,]\d| ?%)"
    return re.search(pattern, source) is not None


class GroundingValidator:
    """Enforces Meridian Research's trust contract: all claims must cite real retrieved passages."""

    def __init__(self, strict: bool = True) -> None:
        self.strict = strict

    def validate(
        self,
        answer: GroundedAnswer,
        retrieved_passages: Sequence[RetrievedPassage],
        *,
        requires_evidence: bool | None = None,
    ) -> ValidationResult:
        """Validate that all citations in the answer map to real retrieved context.

        Args:
            answer: The model's structured GroundedAnswer.
            retrieved_passages: All passages that were provided to the model in context.
            requires_evidence: Filing intent, including when retrieval returned no passages.
                Standalone callers default to whether any passages were retrieved.

        Returns:
            ValidationResult with verified citations, invalid citations, and error details.
        """
        passage_map: dict[uuid.UUID, RetrievedPassage] = {
            p.chunk_id: p for p in retrieved_passages
        }

        verified: list[CitationItem] = []
        invalid: list[CitationItem] = []
        errors: list[str] = []

        counts = Counter(c.citation_label for c in answer.citations)
        markers = inline_markers(answer.answer)
        for cit in answer.citations:
            label = cit.citation_label
            if not valid_label(label):
                errors.append("Invalid citation label.")
                invalid.append(cit)
                continue
            if counts[label] > 1:
                errors.append(f"Duplicate citation definition for {label}.")
                invalid.append(cit)
                continue
            if label not in markers:
                errors.append(f"Unused citation definition for {label}.")
                invalid.append(cit)
                continue

            if cit.chunk_id not in passage_map:
                msg = f"Citation {cit.citation_label} references non-existent chunk ID {cit.chunk_id}."
                errors.append(msg)
                invalid.append(cit)
                logger.warning("Unverified citation")
                continue

            passage = passage_map[cit.chunk_id]

            # Validate company/ticker consistency
            if cit.ticker.upper() != passage.ticker.upper():
                msg = (
                    f"Citation {cit.citation_label} ticker mismatch: "
                    f"claimed {cit.ticker}, actual {passage.ticker}."
                )
                errors.append(msg)
                invalid.append(cit)
                logger.warning("Unverified citation")
                continue

            if cit.fiscal_year != passage.fiscal_year:
                errors.append(f"Citation {cit.citation_label} filing year mismatch.")
                invalid.append(cit)
                continue

            if not _contains_quote(passage.text, cit.snippet):
                errors.append(
                    f"Citation {cit.citation_label} snippet does not match the cited chunk."
                )
                invalid.append(cit)
                continue

            verified.append(cit)

        if requires_evidence is None:
            requires_evidence = bool(retrieved_passages)
        errors.extend(evidence_errors(answer, verified, requires_evidence))

        # 4. Fail-closed decision
        is_valid = not self.strict or not errors

        sanitized_text = answer.answer
        if not is_valid:
            sanitized_text = (
                "I could not verify this answer against the retrieved filings. "
                "Please try a narrower question or specify the company and fiscal year."
            )
            logger.error("Grounding validation failed with %d errors.", len(errors))

        return ValidationResult(
            is_valid=is_valid,
            verified_citations=verified,
            invalid_citations=invalid,
            errors=errors,
            sanitized_answer=sanitized_text,
        )
