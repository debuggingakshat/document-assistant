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


def offline_retriever(monkeypatch, corpus):
    branches = {}

    def search(
        *,
        ticker,
        fiscal_year,
        limit,
        comparison=None,
        query_text=None,
        query_embedding=None,
        **kwargs,
    ):
        phrase = query_embedding is not None
        rows = _rank(
            *corpus,
            query_embedding or query_text,
            ticker,
            fiscal_year,
            len(corpus[0]) if comparison else limit,
            phrases=phrase,
        )
        if comparison:
            # Simulate the SQL window before truncating either branch.
            counts = Counter()
            candidates = []
            for row in rows:
                if row.ticker not in comparison.tickers:
                    continue
                if comparison.years and row.fiscal_year not in comparison.years:
                    continue
                key = (row.ticker, row.fiscal_year if comparison.over_time else None)
                counts[key] += 1
                candidates.append((counts[key], row))
            candidates.sort(key=lambda item: item[0])
            rows = [row for _, row in candidates[:limit]]
        branches[phrase] = rows
        return rows

    monkeypatch.setattr(retriever, "search_keyword", search)
    monkeypatch.setattr(retriever, "search_semantic", search)
    engine = MagicMock()
    embedding = Mock()
    embedding.embed_text.side_effect = lambda text: text
    return retriever.Retriever(engine=engine, embedder=embedding), branches


def _retrieve(monkeypatch, corpus, question):
    service, branches = offline_retriever(monkeypatch, corpus)
    plan = plan_retrieval(question, [])
    hits = service.retrieve(plan.query, plan.ticker, plan.fiscal_year)
    assert set(branches) == {False, True}
    return hits, branches


@pytest.mark.parametrize("case", _CASES, ids=range(1, 37))
def test_starter_ranks(monkeypatch, corpus, case):
    hits, branches = _retrieve(monkeypatch, corpus, case["question"])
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


# Evaluation only. Frozen before comparing 76190fc and 103d6ec. Do not tune
# retrieval on these questions. Scores pin the paired review to those revisions.
_UNSEEN = json.loads(Path(__file__).with_name("unseen_filings.json").read_text())


def test_unseen_inventory():
    assert len(_UNSEEN) == len({q for _, _, q, _ in _UNSEEN}) == 20
    assert Counter(t for t, _, _, _ in _UNSEEN) == dict.fromkeys(
        ("AAPL", "AMZN", "GOOGL", "MSFT", "NVDA"), 4
    )
    assert not {q for _, _, q, _ in _UNSEEN}.intersection(c["question"] for c in _CASES)
    assert not {(t, y) for t, y, _, _ in _UNSEEN}.intersection(
        (t, y) for c in _CASES for t, y, _ in c["excerpts"]
    )


def _rank_of(hits, ticker, year, *fragments):
    return next(
        (
            i
            for i, hit in enumerate(hits, 1)
            if hit.ticker == ticker
            and hit.fiscal_year == year
            and all(fragment in hit.text for fragment in fragments)
        ),
        None,
    )


def test_unseen_filing_ranks(monkeypatch, corpus):
    ranks = []
    for ticker, year, question, quote in _UNSEEN:
        assert any(
            row.ticker == ticker and row.fiscal_year == year and quote in row.chunk_text
            for row, _, _ in corpus[0]
        ), question
        hits, _ = _retrieve(monkeypatch, corpus, question)
        ranks.append(_rank_of(hits, ticker, year, quote))
    print("Evaluation ranks in fixture order", ranks)
    print("MRR@5", sum(1 / r for r in ranks if r) / len(ranks))
    assert ranks.count(1) >= 18
    # An aggregate improvement should not hide losing an earlier top-five hit.
    missed = {i for i, rank in enumerate(ranks, 1) if rank is None}
    assert not missed


# Alternative evidence is scored separately. Keep the original exact anchors
# unchanged, including the distinction between a pool hit and a missing row.
_ALTERNATIVES = {
    7: ("GOOGL", 2024, "**Revenues:**", "| Google Cloud | 26,280 | 33,088 | 43,229 |"),
    10: ("AMZN", 2024, "**AWS**", "| Operating income | $22,841 | $24,631 | $39,834 |"),
    12: ("AMZN", 2024, "| Free cash flow | 36,813 | 38,219 |"),
    35: ("GOOGL", 2025, "As of December 31, 2025, Alphabet had 190,820 employees."),
}


@pytest.mark.parametrize("number", _ALTERNATIVES)
def test_alternative_evidence(monkeypatch, corpus, number):
    hits, _ = _retrieve(monkeypatch, corpus, _CASES[number - 1]["question"])
    assert _rank_of(hits, *_ALTERNATIVES[number]) is not None


_TRANSFER = json.loads(Path(__file__).with_name("transfer_2021.json").read_text())


def test_transfer_inventory():
    previous = {(t, y) for t, y, _, _ in _UNSEEN}
    previous.update((t, y) for c in _CASES for t, y, _ in c["excerpts"])
    assert len({q for _, _, q, _ in _TRANSFER}) == len(_TRANSFER) == 20
    assert not previous.intersection((t, 2021) for t, _, _, _ in _TRANSFER)
    assert Counter((t, group) for t, group, _, _ in _TRANSFER) == {
        (t, group): 2
        for t in ("AAPL", "AMZN", "GOOGL", "MSFT", "NVDA")
        for group in ("related", "other")
    }


def test_transfer_ranks(monkeypatch, corpus):
    # Freeze the targets before comparing revisions. Only score citable owners.
    ranks = []
    for ticker, group, question, anchor in _TRANSFER:
        owners = {
            row.id
            for row, _, _ in corpus[0]
            if row.ticker == ticker
            and row.fiscal_year == 2021
            and anchor in row.chunk_text
        }
        assert owners, question
        hits, branches = _retrieve(monkeypatch, corpus, question)
        rank = _rank_of(hits, ticker, 2021, anchor)
        pool = any(row.id in owners for rows in branches.values() for row in rows)
        ranks.append(rank)
        print(ticker, group, rank or ("pool" if pool else "outside"), question)
    print("FY2021", ranks)
    assert ranks.count(1) >= 15
    assert {i for i, rank in enumerate(ranks, 1) if rank is None} <= {2, 6}


# Reviewed after scoring. Report separately from the frozen exact references.
_TRANSFER_ALTERNATIVES = {
    2: ("**Net sales:**", "| Services | 68,425 | 53,768 | 46,291 |"),
    6: ("**Year-over-year Percentage Growth:**", "| AWS | 30 | 37 |"),
}


@pytest.mark.parametrize("number", _TRANSFER_ALTERNATIVES)
def test_transfer_alternative(monkeypatch, corpus, number):
    ticker, _, question, anchor = _TRANSFER[number - 1]
    hits, _ = _retrieve(monkeypatch, corpus, question)
    rank = _rank_of(hits, ticker, 2021, *_TRANSFER_ALTERNATIVES[number])
    print("Alternative", number, rank)
    assert rank or _rank_of(hits, ticker, 2021, anchor)
