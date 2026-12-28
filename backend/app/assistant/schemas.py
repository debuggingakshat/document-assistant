"""Structured schemas for grounded assistant answers and citations."""

import re
import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

CitationId = Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)]


class _Source(BaseModel):
    chunk_id: uuid.UUID
    ticker: str = Field(description="Company stock ticker, e.g. AAPL")
    company_name: str = Field(default="", description="Full company name")
    fiscal_year: int = Field(description="Filing fiscal year, e.g. 2024")
    filing_type: str = Field(default="10-K", description="Filing type, e.g. 10-K")
    section: str = Field(
        default="", description="Section or item heading, e.g. Item 7. MD&A"
    )
    snippet: str = Field(
        default="",
        description="Prefer the exact excerpt key (e.g. @2) from this chunk, or one continuous verbatim quote. No splicing.",
    )


class CitationItem(_Source):
    """Validated through the existing publication contract."""

    citation_label: str


class DraftCitation(_Source):
    model_config = ConfigDict(extra="forbid")
    citation_id: CitationId = Field(
        description="Unique positive integer for this source definition."
    )
    snippet: str = Field(
        min_length=1,
        description="Required. Use a listed @N key, an inclusive @N..@M range in this chunk, or a continuous verbatim quote.",
    )

    @field_validator("snippet")
    @classmethod
    def check_snippet(cls, value: str) -> str:
        if not any(char.isalnum() for char in value):
            raise ValueError("Supply an excerpt key or verbatim source words.")
        return value.strip()


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(
        min_length=1,
        description="One sentence or Markdown row without citation markers.",
    )
    citation_ids: list[CitationId] = Field(
        description="Supporting integer excerpt keys or table_id values in display order. Use [] for uncited text.",
    )

    @field_validator("text")
    @classmethod
    def check_text(cls, text: str) -> str:
        if not text.strip() or re.search(r"\[\s*\^|\[[0-9]+\]", text):
            raise ValueError(
                "Supply plain claim text and put integer IDs in citation_ids."
            )
        return text

    def render(self) -> str:
        if not self.citation_ids:
            return self.text
        markers = "".join(f"[^{i}]" for i in self.citation_ids)
        text = self.text.rstrip()
        if text.startswith("|") and text.endswith("|"):
            return f"{text[:-1].rstrip()} {markers} |"
        if text.endswith((".", "!", "?")):
            return f"{text[:-1]} {markers}{text[-1]}"
        return f"{text} {markers}"


class _AnswerMetadata(BaseModel):
    has_sufficient_evidence: bool = Field(
        default=True,
        description="False for refusals, abstentions or partial evidence. Keep verified citations for supported parts. True for complete answers and general finance explanations.",
    )
    refusal_reason: str | None = Field(
        default=None,
        description="Set if the request was refused due to scope (e.g. stock trading advice, non-coverage entity, or non-financial domain topic). Leave None for corporate finance definitions.",
    )
    suggested_followups: list[str] = Field(
        default_factory=list,
        max_length=3,
        description="Up to three concise, highly substantive follow-up research questions an equity research analyst would ask next based on this disclosure and filings.",
    )


class AnswerDraft(_AnswerMetadata):
    """Model output. The backend owns citation formatting."""

    model_config = ConfigDict(extra="forbid")
    answer: list[Claim] = Field(
        min_length=1, description="Ordered claims, joined with newlines."
    )
    citations: list[DraftCitation] = Field(
        default_factory=list,
        description="Leave empty when using the supplied integer excerpt or table IDs.",
    )


class GroundedAnswer(_AnswerMetadata):
    """The structured answer used by validation, streaming and persistence."""

    answer: str = Field(min_length=1)
    citations: list[CitationItem] = Field(default_factory=list)
