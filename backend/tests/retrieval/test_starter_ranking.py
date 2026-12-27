"""Offline lexical simulation. Neither branch estimates live vector-search quality."""

import json
import math
import re
from collections import Counter
from itertools import pairwise
from pathlib import Path
from unittest.mock import MagicMock, Mock
from uuid import UUID

import pytest

from app.chat.orchestrator import plan_retrieval
from app.retrieval import retriever
from app.retrieval.models import RetrievedChunk
from app.retrieval.queries import extract_salient_keywords

_ROOT = Path(__file__).resolve().parents[3]
_CASES = json.loads((_ROOT / "backend/tests/chat/starter_excerpts.json").read_text())


def _blocks(path):
    """Keep contiguous table rows together with the nearest section heading."""
    heading = ""
    for block in re.split(r"\n\s*\n", path.read_text()):
        text = " ".join(block.split())
        if text.startswith("#"):
            heading = text
        elif text:
            yield heading, text


@pytest.fixture(scope="module")
def corpus():
    files = sorted((_ROOT / "data/markdown").glob("*/*_10-k_*.md"))
    if len(files) < 25:
        pytest.skip("Local SEC corpus unavailable")
    assert len(files) == 25
    index = []
    frequency = Counter()
    for doc, path in enumerate(files, 1):
        ticker, _, date, _ = path.stem.split("_")
        for i, (heading, text) in enumerate(_blocks(path)):
            row = RetrievedChunk(
                id=UUID(int=len(index) + 1),
                document_id=UUID(int=doc),
                chunk_index=i,
                ticker=ticker.upper(),
                company_name=ticker,
                fiscal_year=int(path.parent.name),
                filing_date=date,
                filing_type="10-K",
                chunk_text=text,
                metadata={"is_table": text.startswith("|"), "headings": [heading]},
                token_count=len(text.split()),
            )
            terms = re.findall(r"[\w-]+", f"{heading} {text}".lower())
            counts = Counter(terms)
            frequency.update(counts.keys())
            index.append((row, counts, " ".join(terms)))
    return index, {
        word: math.log((len(index) + 1) / n) for word, n in frequency.items()
    }


def _rank(index, weights, query, ticker, year, limit, *, phrases):
    terms = extract_salient_keywords(query.replace('"', ""))
    pairs = [f"{a} {b}" for a, b in pairwise(terms)]
    scores = []
    for row, counts, text in index:
        if (ticker and row.ticker != ticker) or (year and row.fiscal_year != year):
            continue
        score = sum(
            weights.get(t, 0) * counts[t] / (counts[t] + 1 + row.token_count / 100)
            for t in terms
            if t in counts
        )
        if score:
            if phrases:
                score += 4 * sum(pair in text for pair in pairs)
            scores.append((score, row))
    return [r for _, r in sorted(scores, key=lambda x: -x[0])[:limit]]


@pytest.mark.parametrize("case", _CASES, ids=range(1, 37))
def test_starter_ranks(monkeypatch, corpus, case):
    branches = {}

    def search(
        *, ticker, fiscal_year, limit, query_text=None, query_embedding=None, **kwargs
    ):
        phrase = query_embedding is not None
        rows = _rank(
            *corpus,
            query_embedding or query_text,
            ticker,
            fiscal_year,
            limit,
            phrases=phrase,
        )
        branches[phrase] = rows
        return rows

    monkeypatch.setattr(retriever, "search_keyword", search)
    monkeypatch.setattr(retriever, "search_semantic", search)
    engine = MagicMock()
    embedding = Mock()
    embedding.embed_text.side_effect = lambda text: text
    plan = plan_retrieval(case["question"], [])
    hits = retriever.Retriever(engine=engine, embedder=embedding).retrieve(
        plan.query, plan.ticker, plan.fiscal_year
    )
    assert set(branches) == {False, True}
    ranks = []
    for ticker, year, quote in case["excerpts"]:
        assert any(
            row.ticker == ticker and row.fiscal_year == year and quote in row.chunk_text
            for row, _, _ in corpus[0]
        ), "Expected excerpt unavailable in this corpus"
        candidates = {
            r.id
            for rows in branches.values()
            for r in rows
            if r.ticker == ticker and r.fiscal_year == year and quote in r.chunk_text
        }
        rank = next(
            (i for i, r in enumerate(hits, 1) if r.chunk_id in candidates), None
        )
        ranks.append(rank if rank else "pool" if candidates else None)
    print(case["question"], ranks)
    assert len(hits) == len({hit.chunk_id for hit in hits}) == 5
    # Retain evidence already found. Equivalent passages elsewhere are not scored.
    for baseline, actual in zip(case["offline_ranks"], ranks, strict=True):
        if baseline == "pool":
            assert actual is not None
        elif isinstance(baseline, int):
            assert isinstance(actual, int) and actual <= baseline
