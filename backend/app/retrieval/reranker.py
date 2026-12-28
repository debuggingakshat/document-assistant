"""Heuristic re-ranker for post-retrieval financial candidate scoring."""

import logging
import re
from collections.abc import Sequence

from app.periods import fiscal_filter
from app.retrieval.expansion import (
    geographic_sales,
    research_staffing,
    sales_contributor,
)
from app.retrieval.financial_rows import eligible_row
from app.retrieval.joint_measures import joint_measures
from app.retrieval.models import FusedChunk, RetrievedChunk

logger = logging.getLogger(__name__)

NUMERIC_FINANCIAL_PATTERN = re.compile(
    r"(\$\s*[\d,]+(?:\.\d+)?|\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b|\b\d+(?:\.\d+)?\s*%)"
)


# Filing prose and flattened tables use different names for the same evidence.
_DISCLOSURES = (
    (r"headcount|employees", r"\d,\d{3} (?:full-time|employees|people)"),
    (r"purchase obligations", r"outstanding.{0,80}obligations.{0,50}\$"),
    (r"repurchases?", r"repurchased \d"),
    (r"dividends?", r"payments for dividends"),
    (
        r"growth trajectory|revenue growth",
        r"(?:sales|revenues?) (?:grew|increased|decreased) (?:\$|\d)",
    ),
    (r"acquisition", r"points of .{0,40}impact"),
    (r"compar\w*.*gross margin", r"gross margin (?:percentage:|increased to \d)"),
    (r"percentage", r"rate (?:increased|decreased|was).{0,40}%"),
    (
        r"compar\w*.*(?:capital expenditures|capex)",
        r"(?:purchases of|additions to) property and equipment(?:, 20\d\d =|\s*\|)",
    ),
    (r"shipping costs", r"shipping costs were \$"),
    (r"operating margins?", r"operating income was \$"),
)
_ROW = re.compile(
    r"(?:^|\||\n|\. )\s*([a-z][a-z &,/-]{2,90}?)\s*(?:\(\d\)\s*)?"
    r"(?:\||, (20\d\d) =)\s*(?=\(?\$?\d)"
)
_GENERIC = {"total", "year", "per share", "growth", "rate", "amount", "share", "costs"}


def _requested_rows(query: str, text: str) -> list[str]:
    target = fiscal_filter(query)
    labels = (
        label.removesuffix(" total")
        for label, year in _ROW.findall(text)
        if not year or target is None or int(year) == target
    )
    return [
        label
        for label in labels
        if label not in _GENERIC and re.search(rf"\b{re.escape(label)}\b", query)
    ]


def _base_evidence_bonus(query: str, chunk: RetrievedChunk) -> float:
    text = chunk.chunk_text.lower()
    staffing = research_staffing(query)
    query = query.lower()
    years = set(re.findall(r"\b(?:fy)?(20\d\d)\b", query))
    # A later annual filing can contain both columns of a comparison.
    bonus = 0.08 if len(years) > 1 and str(chunk.fiscal_year) == max(years) else 0.0
    if re.search(r"\brisk[- ]factors?\b", query) and re.search(
        r"\b(?:adversely|risks?|uncertainties|could)\b", text
    ):
        bonus += 0.25
    if geographic_sales(query):
        # Regional amounts distinguish revenue tables from currency-risk prose.
        amounts = re.findall(
            r"\b(united states|china|japan|taiwan|europe|emea|apac|other countries|other international)"
            r"\b[^.\n]{0,40}?[\d,]+,\d{3}", text,
        )
        if len(set(amounts)) >= 2:
            return bonus + 0.5
    if re.search(r"exchange rate|currenc", query) and re.search(
        r"currenc.{0,100}(?:favorable|impact)", text
    ):
        return bonus + 0.5
    drivers = re.search(r"drove|drivers?|why", query)
    if (
        drivers
        and "revenue" in query
        and "revenue" in text
        and re.search(r"driven by|due to", text)
    ):
        return bonus + 0.30
    if staffing:
        # A company total and an R&D expense can share a passage. Require
        # the count itself to be linked to the department.
        team = re.search(
            r"(?<![\w$,.])(?<!\$ )\d[\d,]* "
            r"(?:(?:employees|people|staff|workers|personnel) (?:in |(?:worked|work|working) in )"
            r"|(?:were |are )?(?:engaged|employed|working|worked|work) in )"
            r"(?:research (?:and|&) development|r&d)\b",
            text,
        )
        return bonus + (0.5 if team else 0)
    if not NUMERIC_FINANCIAL_PATTERN.search(text):
        return bonus
    labels = _requested_rows(query, text)
    if drivers:
        return bonus + (0.5 if labels and "revenue" in query else 0)
    contributor = sales_contributor(query)
    if contributor and (
        contributor in labels
        or re.search(
            rf"\b{re.escape(contributor)} (?:revenues?|sales)\b[^.!?]{{0,65}}\$", text
        )
    ):
        return bonus + 0.5
    # The same issuer can report many unrelated growth figures. Match
    # the named business next to the measure, not elsewhere in the passage.
    if "growth" in query:
        subjects = set(re.findall(r"\b(?:aws|\w+ cloud)\b", query))
        comparison = len(subjects) > 1
        if not comparison:
            subjects = set(
                re.findall(
                    r"\b([\w-]+) (?:revenues?|sales) (?:figures? |amounts? |totals? )?"
                    r"(?:and )?(?:its )?(?:percentage )?growth\b",
                    query,
                )
            )
        if any(
            re.search(
                rf"\b{re.escape(subject)} (?:sales|revenues?) (?:grew|increased|decreased) (?:\$|\d)",
                text,
            )
            for subject in subjects
        ):
            return bonus + 0.6
        if comparison:
            return bonus
    if (
        labels
        and "growth rate" in query
        and len(years) > 1
        and years.issubset(re.findall(r"\b20\d\d\b", text))
    ):
        return bonus + 0.35
    if any(
        re.search(trigger, query) and re.search(pattern, text)
        for trigger, pattern in _DISCLOSURES
    ):
        return bonus + 0.5
    if "calculat" in query and re.search(r"\bless\b|reduced by|minus", text):
        return bonus + 0.35
    if "revenue" in query and any(" " in label for label in labels):
        return bonus + 0.5
    if re.search(r"impact|growth", query) and re.search(
        r"driven by|due to|impact|increased|grew", text
    ):
        bonus += 0.12
    return bonus + (0.18 if labels else 0)


_ROW_FLOOR = 0.50
_JOINT_BONUS = 0.12


def _evidence_bonus(query: str, chunk: RetrievedChunk) -> float:
    bonus = _base_evidence_bonus(query, chunk)
    # The row and base signals can refer to the same evidence. Only the
    # presence of a second requested measure earns an additive bonus.
    if bonus < _ROW_FLOOR and eligible_row(query, chunk):
        bonus = _ROW_FLOOR
    if joint_measures(query, chunk):
        bonus += _JOINT_BONUS
    return bonus


class FinancialCrossEncoderReranker:
    """Two-stage precision re-ranker evaluating query-passage tabular and year alignment."""

    def __init__(
        self,
        rrf_weight: float = 0.85,
        cross_weight: float = 0.15,
    ) -> None:
        self.rrf_weight = rrf_weight
        self.cross_weight = cross_weight

    def score_cross_features(self, query: str, candidate: FusedChunk) -> float:
        """Score deterministic features between user query and candidate passage."""
        chunk = candidate.chunk
        text = chunk.chunk_text.lower()
        score = 0.0

        # 1. Exact Fiscal Year Alignment
        target_year = fiscal_filter(query)
        if target_year is not None:
            if chunk.fiscal_year == target_year:
                score += 0.35
            if re.search(rf"\b{target_year}\b", text):
                score += 0.20

        # 2. Structured Table & Numeric Density
        is_table = bool((chunk.metadata or {}).get("is_table", False))
        if is_table:
            score += 0.25

        num_matches = len(NUMERIC_FINANCIAL_PATTERN.findall(chunk.chunk_text))
        if num_matches >= 3:
            score += 0.20

        return score

    def rerank(
        self,
        query: str,
        candidates: Sequence[FusedChunk],
        top_n: int = 5,
    ) -> list[FusedChunk]:
        """Re-rank candidate passages by fusing RRF score with precision cross-features."""
        if not candidates:
            return []

        max_rrf = max((c.rrf_score for c in candidates), default=1.0)
        scored: list[tuple[float, FusedChunk]] = []

        for c in candidates:
            norm_rrf = (c.rrf_score / max_rrf) if max_rrf > 0 else 0.0
            cross_score = self.score_cross_features(query, c)
            composite = (norm_rrf * self.rrf_weight) + (cross_score * self.cross_weight)

            # At default weights a strong match can offset the missing second
            # RRF vote. A caller disabling cross features gets pure fusion.
            composite += self.cross_weight * _evidence_bonus(query, c.chunk) / 0.15
            updated = FusedChunk(
                chunk=c.chunk,
                rrf_score=composite,
                semantic_rank=c.semantic_rank,
                keyword_rank=c.keyword_rank,
            )
            scored.append((composite, updated))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [item[1] for item in scored[:top_n]]
