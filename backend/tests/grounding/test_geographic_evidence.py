"""Reproduce geography and disclaimer failures at publication without a network."""

import pytest

from app.grounding.validator import GroundingValidator
from tests.chat.test_client_brief import fixture_answer

_MARKDOWN = """| Description | Jan 26, 2025 | Jan 28, 2024 |
|----|----|----|
| Geographic Revenue based upon Customer Billing Location: | (In millions) | |
| United States | $61,257 | $26,966 |
| Singapore (1) | 23,684 | 6,831 |"""
_FLAT = """Geographic Revenue based upon Customer Billing Location:, Jan 26, 2025 = (In millions). Geographic Revenue based upon Customer Billing Location:, Jan 28, 2024 = .
United States, Jan 26, 2025 = $61,257. United States, Jan 28, 2024 = $26,966.
Singapore (1), Jan 26, 2025 = 23,684. Singapore (1), Jan 28, 2024 = 6,831."""


@pytest.mark.parametrize("table", [_MARKDOWN, _FLAT], ids=["markdown", "flat"])
@pytest.mark.parametrize(
    "country,figure,valid",
    [
        ("United States", "$61,257 million", True),
        ("Singapore", "23,684 million", True),
        ("Singapore", "$61,257 million", False),
        ("United States", "$26,966 million", False),
        ("United States", "$61,258 million", False),
        ("United States", "$61,257 billion", False),
    ],
)
def test_geographic_binding(table, country, figure, valid):
    row, answer = fixture_answer("NVDA")
    row.text = row.full_context_text = answer.citations[0].snippet = table
    row.is_table = True
    row.fiscal_year = answer.citations[0].fiscal_year = 2025
    answer.answer = f"NVIDIA {country} revenue was {figure} in 2025 [^1]."
    result = GroundingValidator().validate(answer, [row], phase="publication")
    assert result.is_valid is valid


@pytest.mark.parametrize(
    "table,excerpt,claim",
    [
        (
            _FLAT,
            "United States, Jan 26, 2025 = $61,257.",
            "Singapore, Jan 26, 2025 = $61,257 [^1].",
        ),
        (
            _MARKDOWN,
            "| United States | $61,257 | $26,966 |",
            "| Singapore | $61,257 | $26,966 [^1] |",
        ),
    ],
)
def test_copied_amounts_cannot_change_country(table, excerpt, claim):
    row, answer = fixture_answer("NVDA")
    row.text = row.full_context_text = table
    row.is_table = True
    row.fiscal_year = answer.citations[0].fiscal_year = 2025
    answer.citations[0].snippet = excerpt
    answer.answer = claim
    assert (
        not GroundingValidator().validate(answer, [row], phase="publication").is_valid
    )
