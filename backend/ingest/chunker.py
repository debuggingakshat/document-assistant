"""Docling-based document chunking module with OpenAI tiktoken calibration."""

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tiktoken
from docling.chunking import HybridChunker
from docling.document_converter import DocumentConverter
from docling_core.transforms.chunker.hierarchical_chunker import (
    ChunkingDocSerializer,
    ChunkingSerializerProvider,
    TripletTableSerializer,
)
from docling_core.transforms.chunker.tokenizer.base import BaseTokenizer
from docling_core.transforms.serializer.common import create_ser_result

logger = logging.getLogger(__name__)

DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_MAX_TOKENS = 800


class OpenAITiktokenTokenizer(BaseTokenizer):
    """Tiktoken-backed tokenizer for Docling HybridChunker.

    Ensures exact token-length compliance with OpenAI text-embedding-3 models
    without requiring external HuggingFace downloads or mismatching token boundaries.
    """

    def __init__(
        self,
        model_name: str = DEFAULT_EMBEDDING_MODEL,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> None:
        super().__init__()
        try:
            self._encoding = tiktoken.encoding_for_model(model_name)
        except KeyError:
            self._encoding = tiktoken.get_encoding("cl100k_base")
        self._max_tokens = max_tokens

    def get_tokenizer(self) -> Any:
        return self._encoding

    def get_max_tokens(self) -> int:
        return self._max_tokens

    def count_tokens(self, text: str) -> int:
        return len(self._encoding.encode(text))


@dataclass
class FilingTableSerializer(TripletTableSerializer):
    """Keep the existing citation triplets, with line breaks at row boundaries."""

    tokenizer: BaseTokenizer

    def serialize(self, *, item, doc, doc_serializer, **kwargs):
        if item.data.num_rows < 2 or item.data.num_cols < 2:
            return super().serialize(
                item=item, doc=doc, doc_serializer=doc_serializer, **kwargs
            )
        frame = item.export_to_dataframe(doc=doc)
        columns = list(frame.columns)
        lines = [str(columns[0]).strip() or "Description"]
        for row in frame.itertuples(index=False, name=None):
            cells = [
                f"{row[0]}, {column} = {value}."
                for column, value in zip(columns[1:], row[1:], strict=True)
            ]
            line = " ".join(cells)
            if (
                self.tokenizer.count_tokens(lines[0] + "\n" + line + "\n")
                > self.tokenizer.get_max_tokens()
            ):
                lines.extend(cells)
            else:
                lines.append(line)
        return create_ser_result(text="\n".join(lines), span_source=item)

    def get_header_and_body_lines(self, *, table_text, **kwargs):
        lines = table_text.splitlines(keepends=True)
        return lines[:1], lines[1:]


@dataclass
class FilingSerializerProvider(ChunkingSerializerProvider):
    tokenizer: BaseTokenizer

    def get_serializer(self, doc):
        return ChunkingDocSerializer(
            doc=doc, table_serializer=FilingTableSerializer(tokenizer=self.tokenizer)
        )


class DocumentChunker:
    """Chunks normalized Markdown documents into semantic passages."""

    def __init__(
        self,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        model_name: str = DEFAULT_EMBEDDING_MODEL,
    ) -> None:
        self.max_tokens = max_tokens
        self.tokenizer = OpenAITiktokenTokenizer(
            model_name=model_name, max_tokens=max_tokens
        )
        self.chunker = HybridChunker(
            tokenizer=self.tokenizer,
            serializer_provider=FilingSerializerProvider(tokenizer=self.tokenizer),
        )
        self.converter = DocumentConverter()

    def chunk_file(
        self,
        file_path: Path,
        doc_meta: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Chunk a Markdown filing and return a list of chunk dictionaries.

        Each dictionary contains:
            - chunk_index: int
            - chunk_text: str
            - token_count: int
            - metadata: dict (headings, ticker, fiscal_year, is_table, etc.)
        """
        if not file_path.exists():
            msg = f"Markdown file not found: {file_path}"
            raise FileNotFoundError(msg)

        text_content = file_path.read_text(encoding="utf-8")
        if not text_content.strip():
            logger.warning("Empty file: %s", file_path)
            return []

        conv_res = self.converter.convert(file_path)
        docling_doc = conv_res.document
        raw_chunks = list(self.chunker.chunk(docling_doc))

        cleaned_chunks: list[dict[str, Any]] = []
        seen_hashes: set[str] = set()
        chunk_idx = 0

        base_meta = doc_meta or {}

        for raw_chunk in raw_chunks:
            chunk_text = raw_chunk.text.strip()
            if not chunk_text:
                continue

            # Accurate token count
            token_count = self.tokenizer.count_tokens(chunk_text)
            if token_count == 0:
                continue

            # Extract headings path
            headings: list[str] = []
            if raw_chunk.meta and getattr(raw_chunk.meta, "headings", None):
                headings = [
                    h.strip() for h in raw_chunk.meta.headings if h and h.strip()
                ]

            # Detect if chunk includes a table
            is_table = False
            if raw_chunk.meta and getattr(raw_chunk.meta, "doc_items", None):
                for item in raw_chunk.meta.doc_items:
                    label = str(getattr(item, "label", "")).lower()
                    if "table" in label:
                        is_table = True
                        break

            # Identical table rows can occupy different positions in a filing.
            if not is_table:
                content_hash = hashlib.sha256(chunk_text.encode("utf-8")).hexdigest()
                if content_hash in seen_hashes:
                    continue
                seen_hashes.add(content_hash)

            chunk_meta = {
                **base_meta,
                "headings": headings,
                "is_table": is_table,
                "file_name": file_path.name,
            }

            cleaned_chunks.append(
                {
                    "chunk_index": chunk_idx,
                    "chunk_text": chunk_text,
                    "token_count": token_count,
                    "metadata": chunk_meta,
                }
            )
            chunk_idx += 1

        logger.info(
            "Chunked %s into %d chunks (max tokens: %d)",
            file_path.name,
            len(cleaned_chunks),
            self.max_tokens,
        )
        return cleaned_chunks
