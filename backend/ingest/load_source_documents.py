"""Load normalized Markdown SEC filings into Supabase source_documents table."""

import json
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import insert, select, update

from app.database.engine import get_default_engine
from app.database.models import DocumentChunk, SourceDocument

# Map of supported tickers to full corporate names
COMPANY_NAMES: dict[str, str] = {
    "AAPL": "Apple Inc.",
    "MSFT": "Microsoft Corporation",
    "NVDA": "NVIDIA Corporation",
    "AMZN": "Amazon.com, Inc.",
    "GOOGL": "Alphabet Inc.",
}

BACKEND_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BACKEND_DIR.parent
MARKDOWN_DIR = ROOT_DIR / "data" / "markdown"
MANIFEST_PATH = MARKDOWN_DIR / "manifest.json"


def read_filings() -> list[dict[str, Any]]:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    filings = manifest["filings"]
    if not filings or any(
        manifest.get(key, len(filings)) != len(filings)
        for key in ("converted_count", "downloaded_count")
    ):
        raise ValueError("Empty or incomplete Markdown manifest")
    seen = set()
    payloads = []
    for filing in filings:
        accession_number = filing["accession_number"].strip()
        if not accession_number or accession_number in seen:
            raise ValueError(f"Missing or duplicate accession: {accession_number}")
        seen.add(accession_number)
        rel_path = filing["local_path"]
        content_md = read_markdown(rel_path)
        ticker = filing["ticker"]
        company_name = COMPANY_NAMES.get(ticker, ticker)
        filing_type = filing["form"]
        filing_date = filing.get("filing_date", "")
        report_date = filing["report_date"]
        source_url = filing.get("source_url", "")

        fiscal_year = date.fromisoformat(report_date).year

        metadata = {
            "cik": filing.get("cik"),
            "report_date": report_date,
            "primary_document": filing.get("primary_document"),
            "html_path": filing.get("html_path"),
            "markdown_path": rel_path,
            "markdown_chars": len(content_md),
        }

        payload: dict[str, Any] = {
            "ticker": ticker,
            "company_name": company_name,
            "filing_type": filing_type,
            "filing_date": filing_date,
            "fiscal_year": fiscal_year,
            "accession_number": accession_number,
            "source_url": source_url,
            "content_md": content_md,
            "metadata": metadata,
        }

        payloads.append(payload)
    return payloads


def read_markdown(relative_path: str) -> str:
    path = (MARKDOWN_DIR / relative_path).resolve()
    if not path.is_relative_to(MARKDOWN_DIR.resolve()) or path.suffix != ".md":
        raise ValueError(f"Invalid Markdown path: {relative_path}")
    content = path.read_text(encoding="utf-8")
    if not content.strip():
        raise ValueError(f"Empty filing: {relative_path}")
    return content


def load_source_documents() -> list[dict[str, Any]]:
    """Refresh the catalog atomically, keeping indexed source text stable."""
    payloads = read_filings()
    sources = SourceDocument.__table__
    loaded = []
    with get_default_engine().begin() as conn:
        for payload in payloads:
            accession = payload["accession_number"]
            prior = (
                conn.execute(
                    select(sources)
                    .where(
                        sources.c.accession_number == accession,
                        sources.c.metadata["retired_index"].as_string().is_(None),
                    )
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if prior is None:
                stmt = insert(sources)
            else:
                changed = any(
                    prior[key] != payload[key]
                    for key in ("content_md", "ticker", "fiscal_year", "filing_type")
                )
                if changed and conn.scalar(
                    select(DocumentChunk.id)
                    .where(DocumentChunk.document_id == prior["id"])
                    .limit(1)
                ):
                    raise ValueError(
                        f"Indexed filing {accession} needs safe replacement"
                    )
                payload["metadata"] = {
                    **(prior["metadata"] or {}),
                    **payload["metadata"],
                }
                stmt = update(sources).where(sources.c.id == prior["id"])
            row = conn.execute(stmt.values(payload).returning(sources)).mappings().one()
            loaded.append(dict(row))
    return loaded


if __name__ == "__main__":
    print(f"Loaded {len(load_source_documents())} filings")
