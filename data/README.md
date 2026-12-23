# Data — Document Assistant Corpus & Ingestion

This directory contains the SEC EDGAR 10-K filings corpus and the multi-stage conversion pipeline used by **Document Assistant**.

---

## Directory Structure

```text
data/
├── downloads/           # Raw SEC EDGAR .htm filings grouped by fiscal year (gitignored)
│   ├── 2021/
│   ├── 2022/
│   ├── 2023/
│   ├── 2024/
│   └── 2025/
├── markdown/            # Cleaned, standardized Markdown filings produced by Docling + Table Cleaner
│   ├── manifest.json    # Metadata registry for all 25 filings (tickers, dates, accessions)
│   ├── 2021/
│   ├── 2022/
│   ├── 2023/
│   ├── 2024/
│   └── 2025/
├── filings.json         # Pinned SEC metadata and raw HTML SHA-256 checksums
├── download.py          # Script to fetch SEC EDGAR 10-K filings from sec.gov
└── convert_to_markdown.py # Normalization pipeline: SEC Table Cleaner + Docling conversion
```

---

## Pipeline Workflow

1. **Download raw filings** with a descriptive name and real contact email in the SEC user agent. Set `SEC_USER_AGENT` in your shell before running the command.
   ```bash
   uv run data/download.py --user-agent "${SEC_USER_AGENT:?Set your name and contact email}"
   ```
   [filings.json](filings.json) fixes the 25 original 10-Ks for AAPL, MSFT, NVDA, AMZN and GOOGL. Directories and the converter’s `--year` filter use the fiscal period end (`report_date`). Filenames use the filing date. For example, Amazon’s December 2025 report was filed in February 2026.

   Add `--output-dir PATH` for a separate destination. Rerun the same command after an interruption. Verified files are reused, and the script replaces the output manifest only after all 25 files pass. A checksum mismatch stops the run. Compare the local file and SEC response in scratch storage before changing any pins. Refresh the corpus deliberately by reviewing the filing metadata and HTML hashes together.

   Run the offline tests from the repository root with `python3.12 -m unittest discover -s data` or a newer Python.

2. **Clean & Convert to Markdown**:
   ```bash
   uv run python data/convert_to_markdown.py
   ```
   The cleaner uses row and column spans to align values with their headers before removing spacers. Empty financial cells stay empty. Split currency symbols, percentages and parentheses are joined within a column. Docling converts the normalized HTML into Markdown.

3. **Ingest separately** only after validating the converted corpus. Forced re-indexing can delete chunks referenced by saved citations. Keep it out of routine download checks.

## Table chunks

The ingestion pipeline sets an 800-token budget using tiktoken calibrated for `text-embedding-3-small`. Counts describe that vocabulary. Gemini can count the same text differently.

Each financial cell is written as `row, column = value.` so a value keeps its row label and period. The first column heading carries explicit units from the table or its immediately preceding caption. Docling repeats that heading when splitting a multirow table. Rows that exceed the budget are separated into individual cells. A single cell or heading longer than the budget may still split.

There is no configured sliding overlap. The repeated heading provides context without copying a fixed number of tokens or data rows. Identical table chunks retain their positions. Chunk indices start at zero within each filing. Rebuilding chunks can change those positions, so validate existing citation references before replacing stored data.
