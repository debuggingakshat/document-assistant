"""Grounding enforcement validator verifying citations against retrieved passages."""

import re
import uuid
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from app.assistant.schemas import CitationItem, GroundedAnswer
from app.grounding.evidence import (
    CAUSE_ERROR,
    FIGURE_ERROR,
    INLINE_ERROR,
    MALFORMED_MARKER,
    NO_SOURCE_ERROR,
    copied_table_row,
    cropped_qualification,
    evidence_errors,
    inline_markers,
    missing_table_context,
    valid_label,
)
from app.logging import get_logger
from app.retrieval.models import RetrievedPassage
from app.retrieval.table_units import cell_scale

logger = get_logger(__name__)

_EXCERPT_HINTS = {
    "empty_excerpt": "check source words are present, not just punctuation.",
    "excerpt_not_found": "check continuous excerpt against the exact chunk.",
    "excerpt_boundary": "check complete words and figures, including signs, currency and percentages.",
    "cropped_qualification": "restore qualifying language around the claim, including estimates or forecasts.",
    "missing_table_context": "include the local table heading, units and year header through the cited row.",
}

WITHHELD_ANSWER = (
    "I could not verify this answer against the retrieved filings. "
    "Please try a narrower question or specify the company and fiscal year."
)


WITHHOLDING_MESSAGES = {
    "citation": "I could not verify a citation against the retrieved passages. Try asking for a direct quote from one filing.",
    "figure": "I could not verify a reported figure against its cited excerpt. Try asking for one metric, company and fiscal year.",
    "cause": "I could not verify the causal claim against the retrieved passages. Try asking what factors the company explicitly identified.",
    "inline": "I could not verify a filing claim because it lacked a matching inline citation. Try asking for a specific disclosure from one company.",
}


def _failure_reason(errors: list[str], invalid: list[CitationItem]) -> str | None:
    # A rejected source can also trigger downstream figure and marker errors.
    if invalid:
        return "citation"
    if FIGURE_ERROR in errors:
        return "figure"
    if CAUSE_ERROR in errors:
        return "cause"
    if INLINE_ERROR in errors or NO_SOURCE_ERROR in errors:
        return "inline"
    return None


@dataclass
class ValidationResult:
    """Outcome of grounding validation on a GroundedAnswer."""

    is_valid: bool
    verified_citations: list[CitationItem] = field(default_factory=list)
    invalid_citations: list[CitationItem] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    sanitized_answer: str = ""
    failure_reason: str | None = None
    correction_hints: list[str] = field(default_factory=list)
    citation_failures: dict[str, int] = field(default_factory=dict)


def _quote_failure(text: str, snippet: str, *, partial_cell: bool = False) -> str | None:
    """Match a contiguous quote in the cited chunk, preserving financial notation."""
    quote = " ".join(snippet.split())
    if not any(char.isalnum() for char in quote):
        return "empty_excerpt"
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
    # Imported cells may regain a scale heading during assembly. Always
    # check the completed excerpt before accepting it as evidence.
    table = not partial_cell and ("|" in quote or re.search(r", 20\d\d = ", quote))
    words = [m.start() for m in re.finditer(r"\S+", text)] if table else []
    found = False
    cropped = False
    for match in re.finditer(pattern, source):
        start, end = match.span()
        if cropped_qualification(
            source[max(0, start - 100):start], quote, source[end:end + 100]
        ):
            cropped = True
            continue
        if table:
            # Recover original line breaks after whitespace-normalized matching.
            offset = source[:start].count(" ")
            position = words[offset] + start - source.rfind(" ", 0, start) - 1
            prefix = text[:position]
            first_line = text[position:].partition("\n")[0]
            if missing_table_context(prefix, quote, first_line):
                return "missing_table_context"
        found = True
        if not table:
            break
    if found:
        return None
    if cropped:
        return "cropped_qualification"
    return "excerpt_boundary" if quote in source else "excerpt_not_found"


def _table_excerpt(passage: RetrievedPassage, citation: CitationItem) -> CitationItem:
    """Resolve unique, ordered table cells to one contiguous source span."""
    text = passage.text
    snippet = citation.snippet.strip()
    if not passage.is_table or not re.search(r", 20\d\d = ", snippet):
        return citation
    cells = re.split(r"\s+(?:\.\.\.|…)\s+", snippet)
    if len(cells) == 1 and snippet not in text:
        # Models sometimes omit the separator between distant cells.
        cells = re.split(r"(?<=\.)\s+(?=[^.\n]+, 20\d\d = )", snippet)
    end = 0
    for cell in cells:
        if text.count(cell) != 1 or _quote_failure(text, cell, partial_cell=True):
            return citation
        offset = text.index(cell)
        if offset < end:
            return citation
        if len(cells) > 1 and (
            not re.fullmatch(r"[^.\n]+, 20\d\d = \$?[\d,]+(?:\.\d+)?%?\.", cell)
            or (offset and not text[:offset].rstrip(" ").endswith((".", "\n")))
        ):
            return citation
        end = offset + len(cell)

    start = text.index(cells[0])
    prefix = text[:start]
    headers = list(
        re.finditer(r"\bin (?:thousands|millions|billions|trillions)\b", prefix, re.IGNORECASE)
    )
    if len(headers) == 1:
        start = prefix.rfind("\n", 0, headers[0].start()) + 1
    return citation.model_copy(update={"snippet": text[start:end]})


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
        phase: Literal["offline", "draft", "publication"] = "offline",
    ) -> ValidationResult:
        """Validate that all citations in the answer map to real retrieved context.

        Args:
            phase: Distinguishes repair attempts from publication in diagnostics.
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
        source_hints: dict[str, list[str]] = defaultdict(list)

        failures: Counter[str] = Counter()
        counts = Counter(c.citation_label for c in answer.citations)
        markers = inline_markers(answer.answer)
        for cit in answer.citations:
            label = cit.citation_label
            if not valid_label(label):
                source_hints.setdefault("Use a positive integer label like [^1] in both the answer and citation item.", {})
                errors.append("Invalid citation label.")
                failures["invalid_label"] += 1
                invalid.append(cit)
                continue
            if counts[label] > 1:
                errors.append(f"Duplicate citation definition for {label}.")
                source_hints["keep one definition per label. Give distinct sources distinct markers."].append(label)
                failures["duplicate_label"] += 1
                invalid.append(cit)
                continue
            if label not in markers:
                errors.append(f"Unused citation definition for {label}.")
                source_hints["remove the unused definition or cite it beside the claim it supports."].append(label)
                failures["unused_label"] += 1
                invalid.append(cit)
                continue

            if cit.chunk_id not in passage_map:
                source_hints["check chunk ID against the supplied passages."].append(label)
                msg = f"Citation {cit.citation_label} references non-existent chunk ID {cit.chunk_id}."
                errors.append(msg)
                failures["unknown_chunk"] += 1
                invalid.append(cit)
                continue

            passage = passage_map[cit.chunk_id]

            # Validate company/ticker consistency
            if cit.ticker.upper() != passage.ticker.upper():
                source_hints["check issuer against the cited chunk."].append(label)
                msg = (
                    f"Citation {cit.citation_label} ticker mismatch: "
                    f"claimed {cit.ticker}, actual {passage.ticker}."
                )
                errors.append(msg)
                failures["issuer_mismatch"] += 1
                invalid.append(cit)
                continue

            if cit.fiscal_year != passage.fiscal_year:
                source_hints["check filing year, not the comparison column year."].append(label)
                errors.append(f"Citation {cit.citation_label} filing year mismatch.")
                failures["filing_year_mismatch"] += 1
                invalid.append(cit)
                continue

            cit = _table_excerpt(passage, cit)
            failure = _quote_failure(passage.text, cit.snippet)
            if (
                failure == "missing_table_context"
                and passage.is_table
                and copied_table_row(cit.snippet, passage.text)
            ):
                # Keep the scale and section visible and validate again with
                # the original context. Never synthesize a missing header.
                cit = cit.model_copy(update={"snippet": passage.text})
                failure = _quote_failure(passage.text, cit.snippet)
            if failure:
                source_hints[_EXCERPT_HINTS[failure]].append(label)
                errors.append(
                    f"Citation {cit.citation_label} snippet does not match the cited chunk."
                )
                failures[failure] += 1
                invalid.append(cit)
                continue

            scale = (
                cell_scale(cit.snippet, passage.table_units)
                if passage.table_units
                else None
            )
            if scale and cit.snippet.startswith("Total, "):
                before = passage.text.partition(cit.snippet)[0]
                groups = list(
                    re.finditer(r"(?:^|\n|\. )([^\n.]+), 20\d\d = \.", before)
                )
                if groups:
                    cit = cit.model_copy(
                        update={"snippet": before[groups[-1].start(1) :] + cit.snippet}
                    )
            section = " > ".join(passage.headings)
            if scale:
                section = f"{section} · In {scale}" if section else f"In {scale}"
            verified.append(cit.model_copy(update={"section": section}))

        # Bound examples per correction without dropping less frequent failures.
        hints = []
        for advice, markers_for_advice in source_hints.items():
            labels = list(dict.fromkeys(markers_for_advice))
            if not labels:
                hints.append(advice)
                continue
            examples = " ".join(labels[:5])
            if len(labels) > 5:
                examples += f" and {len(labels) - 5} more"
            hints.append(f"{examples}: {advice}")

        # One count per rejected definition. Error strings can contain private inputs.
        if failures:
            logger.warning(
                "citation_rejected", phase=phase, reasons=dict(failures), verified=len(verified)
            )
        if requires_evidence is None:
            requires_evidence = bool(retrieved_passages)
        errors.extend(evidence_errors(answer, verified, requires_evidence, passage_map, hints))

        # Rejected items already have a repair hint. Only target absent definitions.
        missing = markers - counts.keys()
        if MALFORMED_MARKER in errors or any(not valid_label(label) for label in missing):
            hints.append("Use positive integer markers from [^1] through [^2147483647].")
        # Bound retry feedback even for a draft containing many distinct markers.
        for label in sorted(filter(valid_label, missing), key=lambda item: int(item[2:-1]))[:5]:
            hints.append(
                f"{label}: add a matching citation item from the supplied passages "
                "or remove the unsupported claim and marker."
            )

        # 4. Fail-closed decision
        is_valid = not self.strict or not errors

        reason = None
        sanitized_text = answer.answer
        if not is_valid:
            reason = _failure_reason(errors, invalid)
            sanitized_text = WITHHOLDING_MESSAGES[reason] if reason else WITHHELD_ANSWER
            if not failures:
                logger.error(
                    "grounding_failed", phase=phase, error_count=len(errors),
                    reason=reason, verified=len(verified),
                )

        return ValidationResult(
            is_valid=is_valid,
            verified_citations=verified,
            invalid_citations=invalid,
            errors=errors,
            correction_hints=list(dict.fromkeys(hints)),
            citation_failures=dict(failures),
            failure_reason=reason,
            sanitized_answer=sanitized_text,
        )
