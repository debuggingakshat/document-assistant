import pytest

from app.grounding.evidence import supports_figures


@pytest.mark.parametrize("identifier", ["Item 1B", "Rule 10b-5", "Form 10-K"])
def test_filing_identifiers_are_not_amounts(identifier):
    text = f"Apple discussed regulatory risks under {identifier}."
    assert supports_figures(text, ["Apple discussed regulatory risks."])
    assert not supports_figures(f"{text} Sales reached $1B.", [text])
    assert not supports_figures(f"{text} Sales reached $10B.", [text])
    assert not supports_figures(f"{text} Sales reached $5M.", ["Sales reached $4M."])
    assert supports_figures(f"{text} Sales reached $5M.", ["Sales reached $5M."])
