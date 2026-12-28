"""Resolve a turn's excerpt IDs independently of model-generated metadata."""

from collections.abc import Callable

from app.assistant.schemas import AnswerDraft, DraftCitation
from app.retrieval.models import RetrievedPassage

STRIDE = 10000


def bind_sources(
    draft: AnswerDraft,
    passages: list[RetrievedPassage],
    excerpts: Callable[[str], dict[str, str]],
) -> AnswerDraft:
    used = list(dict.fromkeys(i for claim in draft.answer for i in claim.citation_ids))
    if not any(i >= STRIDE for i in used):
        return draft
    if draft.citations or any(i < STRIDE for i in used):
        # Never accept a conflicting definition for an application-owned ID.
        return draft.model_copy(update={"citations": []})
    refs = {}
    labels = {}
    definitions = []
    cache = {}
    for code in used:
        position, offset = divmod(code, STRIDE)
        if position > len(passages):
            return draft.model_copy(update={"citations": []})
        p = passages[position - 1]
        if p.chunk_id not in cache:
            cache[p.chunk_id] = excerpts(p.text)
        snippet = (
            p.text if not offset and p.is_table else cache[p.chunk_id].get(f"@{offset}")
        )
        if not snippet or not any(c.isalnum() for c in snippet):
            return draft.model_copy(update={"citations": []})
        key = (p.chunk_id, snippet)
        if key not in labels:
            label = len(labels) + 1
            labels[key] = label
            definitions.append(
                DraftCitation(
                    chunk_id=p.chunk_id,
                    ticker=p.ticker,
                    company_name=p.company_name,
                    fiscal_year=p.fiscal_year,
                    filing_type=p.filing_type,
                    citation_id=label,
                    snippet=snippet,
                )
            )
        refs[code] = labels[key]
    claims = [
        c.model_copy(
            update={
                "citation_ids": list(dict.fromkeys(refs[i] for i in c.citation_ids))
            }
        )
        for c in draft.answer
    ]
    return draft.model_copy(update={"answer": claims, "citations": definitions})


def calculation_menu(
    passages: list[RetrievedPassage], question: str, start: int = 0, budget: int = 3500
) -> str:
    """Expose only recomputable claims tied to at least one newly supplied table."""
    import json
    import re

    from app.grounding.financial import calculations

    terms = set(re.findall(r"[a-z0-9]{3,}", question.lower())) - {
        "what",
        "was",
        "how",
        "from",
        "and",
        "their",
        "the",
        "for",
        "using",
        "with",
        "between",
        "change",
        "years",
        "financial",
        "calculate",
    }
    if not any(p.is_table for p in passages[start:]) or budget < 200:
        return ""
    positions = {p.chunk_id: i for i, p in enumerate(passages, 1)}
    ranked = []
    for c in calculations(passages):
        ids = [positions[x] * STRIDE for x in c.sources]
        if max(ids) <= start * STRIDE:
            continue
        words = set(re.findall(r"[a-z0-9]{3,}", c.text.lower()))
        # Years, currency and generic output units must not introduce unrelated rows.
        subject = {
            t.rstrip("s") for t in re.findall(r"[a-z]{3,}", c.inputs[0].metric.lower())
        }
        requested = {t.rstrip("s") for t in terms if t.isalpha()} - {
            "total",
            "reported",
            "unit",
        }
        score = len(subject & requested)
        if "growth" in terms and "growth" in words and subject & {"sale", "revenue"}:
            score += 1
        if "mix" in terms and ("share" in words or "mix" in words):
            score += 4
        if terms & {"margin", "margins"} and "margin" in words:
            score += 4
        if score:
            score += len({t for t in terms & words if t.startswith("fy")})
            ranked.append(
                (
                    score,
                    json.dumps(
                        {"text": c.text, "citation_ids": ids},
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                )
            )
    lines = []
    for _, line in sorted(ranked, key=lambda x: -x[0]):
        if len(line) + 1 <= budget:
            lines.append(line)
            budget -= len(line) + 1
    return "\n".join(lines)
