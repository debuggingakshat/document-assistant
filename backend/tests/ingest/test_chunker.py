"""Offline chunking and Google embedding contract tests."""

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import tiktoken

from ingest.chunker import DocumentChunker, OpenAITiktokenTokenizer
from ingest.embedder import GoogleEmbedder


@pytest.fixture
def local_encoding(monkeypatch: pytest.MonkeyPatch) -> None:
    # Real tiktoken with a tiny byte vocabulary, independent of downloaded BPE files.
    encoding = tiktoken.Encoding(
        "offline-bytes",
        pat_str=r"(?s).",
        mergeable_ranks={bytes([i]): i for i in range(256)},
        special_tokens={},
    )
    monkeypatch.setattr(tiktoken, "encoding_for_model", lambda _: encoding)


def test_tokenizer_token_counting(local_encoding) -> None:
    tokenizer = OpenAITiktokenTokenizer(max_tokens=800)
    assert tokenizer.count_tokens("") == 0
    assert tokenizer.count_tokens("Hello world") == 11
    assert tokenizer.count_tokens("€") == 3
    assert tokenizer.get_max_tokens() == 800


@pytest.mark.integration
def test_production_vocabulary() -> None:
    # The first lookup may download the production vocabulary.
    tokenizer = OpenAITiktokenTokenizer()
    assert tokenizer.count_tokens("Hello world") == 2


def test_chunker_empty_file(tmp_path: Path, local_encoding) -> None:
    """Empty file should produce zero chunks without error."""
    empty_file = tmp_path / "empty.md"
    empty_file.write_text("", encoding="utf-8")

    chunker = DocumentChunker(max_tokens=800)
    chunks = chunker.chunk_file(empty_file)
    assert chunks == []


def test_chunker_deduplication(tmp_path: Path, local_encoding) -> None:
    """Duplicate text passages should be deduplicated."""
    test_file = tmp_path / "duplicates.md"
    content = """# Item 1. Business

Apple manufactures smartphones and consumer electronics.

Apple manufactures smartphones and consumer electronics.
"""
    test_file.write_text(content, encoding="utf-8")

    chunker = DocumentChunker(max_tokens=800)
    chunks = chunker.chunk_file(test_file)

    # Should only produce one unique chunk for the repeated sentence
    chunk_texts = [c["chunk_text"].strip() for c in chunks]
    assert len(chunk_texts) == len(set(chunk_texts))


def test_chunker_metadata_and_tables(tmp_path: Path, local_encoding) -> None:
    """Headings and table detection metadata should be attached to chunks."""
    test_file = tmp_path / "sample.md"
    content = """# Item 1. Business

General description of operations and supply chain.

## Revenue Breakdown

| Segment | Revenue |
| :--- | :--- |
| Products | B |
| Services | B |
"""
    test_file.write_text(content, encoding="utf-8")

    chunker = DocumentChunker(max_tokens=800)
    doc_meta = {"ticker": "AAPL", "fiscal_year": 2024}
    chunks = chunker.chunk_file(test_file, doc_meta=doc_meta)

    assert len(chunks) >= 2
    for c in chunks:
        assert c["metadata"]["ticker"] == "AAPL"
        assert c["metadata"]["fiscal_year"] == 2024
        assert c["token_count"] > 0
        assert c["token_count"] <= 800

    # At least one chunk should be flagged as containing a table
    table_chunks = [c for c in chunks if c["metadata"].get("is_table")]
    assert len(table_chunks) >= 1


def test_google_embedding_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    client = MagicMock()
    monkeypatch.setattr("ingest.embedder.genai.Client", client)
    embed = client.return_value.models.embed_content
    first = SimpleNamespace(values=[0.25] * 768)
    second = SimpleNamespace(values=[0.5] * 768)
    embed.side_effect = [
        SimpleNamespace(embeddings=[first]),
        SimpleNamespace(embeddings=[first, second]),
    ]
    embedder = GoogleEmbedder(api_key="offline", dimensions=768)
    assert embedder.embed_text("Apple net sales") == first.values
    assert embedder.embed_batch(["Text   A", "Text B"]) == [first.values, second.values]
    assert embed.call_args_list[0].kwargs["contents"] == ["Apple net sales"]
    assert embed.call_args.kwargs["contents"] == ["Text A", "Text B"]
    assert embed.call_args.kwargs["config"].output_dimensionality == 768


@pytest.mark.integration
def test_live_embedding_dimensions() -> None:
    key = os.environ.get("TEST_GEMINI_API_KEY")
    if not key:
        pytest.fail("Set TEST_GEMINI_API_KEY to a dedicated test key")
    embedder = GoogleEmbedder(api_key=key)
    vector = embedder.embed_text("Apple net sales for fiscal year 2024.")
    assert len(vector) == 768
    assert all(isinstance(value, float) for value in vector)
    assert [len(row) for row in embedder.embed_batch(["Text A", "Text B"])] == [
        768,
        768,
    ]


def test_split_table_keeps_units_and_complete_rows(tmp_path, local_encoding):
    source = tmp_path / "filing.md"
    source.write_text(
        "| In millions | 2025 | 2024 |\n|---|---|---|\n"
        + "".join(f"| Segment {i} | | ({100 + i}) |\n" for i in range(80))
    )
    chunks = DocumentChunker().chunk_file(source)
    assert len(chunks) > 1
    for index, chunk in enumerate(chunks):
        assert chunk["chunk_index"] == index
        assert chunk["metadata"]["is_table"]
        assert chunk["token_count"] <= 800
        assert "In millions" in chunk["chunk_text"]
    for i in range(80):
        row = f"Segment {i}, 2025 = . Segment {i}, 2024 = ({100 + i})"
        assert sum(chunk["chunk_text"].count(row) for chunk in chunks) == 1


def test_wide_table_splits_between_cells(tmp_path, local_encoding):
    source = tmp_path / "wide.md"
    source.write_text(
        "| In millions | 2025 | 2024 | 2023 | 2022 |\n|---|---|---|---|---|\n"
        "| Operating expenses | 1,222 | 2,333 | 3,444 | 4,555 |\n"
    )
    chunks = DocumentChunker(max_tokens=68).chunk_file(source)
    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk["token_count"] <= 68
        assert chunk["chunk_text"].startswith("In millions")
    for year, amount in enumerate(["4,555", "3,444", "2,333", "1,222"], 2022):
        assert any(
            f"Operating expenses, {year} = {amount}." in c["chunk_text"] for c in chunks
        )


def test_filing_to_chunk_keeps_missing_period_and_footnote(tmp_path, local_encoding):
    from docling.datamodel.base_models import InputFormat

    from ingest.sec_table_cleaner import clean_sec_html

    source = tmp_path / "statement.md"
    html = """<p>Income (in millions):</p><table>
    <tr><td></td><td>2025</td><td>2024</td></tr>
    <tr><td>Services<sup>(1)</sup></td><td></td><td>(1,234)</td></tr>
    <tr><td>Total</td><td>456</td><td>1,000</td></tr></table>"""
    chunker = DocumentChunker()
    doc = chunker.converter.convert_string(
        clean_sec_html(html), format=InputFormat.HTML
    )
    source.write_text(doc.document.export_to_markdown())
    text = "\n".join(c["chunk_text"] for c in chunker.chunk_file(source))
    assert "Description (in millions)" in text
    assert "Services(1), 2025 = . Services(1), 2024 = (1,234)." in text
    assert "Total, 2025 = 456. Total, 2024 = 1,000." in text
