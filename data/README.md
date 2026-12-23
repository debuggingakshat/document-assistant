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

   Run the offline tests from the repository root with `uv run --project backend --locked --group ingest python -m unittest discover -s data`.

2. **Clean & Convert to Markdown**:
   ```bash
   uv run --project backend --locked --group ingest python data/convert_to_markdown.py
   ```
   The cleaner uses row and column spans to align values with their headers before removing spacers. Empty financial cells stay empty. Split currency symbols, percentages and parentheses are joined within a column. Docling converts the normalized HTML into Markdown.

3. **Ingest separately** only after validating the converted corpus. The importer preserves existing chunk IDs. It rejects conflicting text or positions to protect saved citations.

## Table chunks

The ingestion pipeline sets an 800-token budget using tiktoken calibrated for `text-embedding-3-small`. Counts describe that vocabulary. Gemini can count the same text differently.

Each financial cell is written as `row, column = value.` so a value keeps its row label and period. The first column heading carries explicit units from the table or its immediately preceding caption. Docling repeats that heading when splitting a multirow table. Rows that exceed the budget are separated into individual cells. A single cell or heading longer than the budget may still split.

There is no configured sliding overlap. The repeated heading provides context without copying a fixed number of tokens or data rows. Identical table chunks retain their positions. Chunk indices start at zero within each filing. Rebuilding chunks can change those positions, so validate existing citation references before replacing stored data.

## Resuming an import

From `backend/`, run `uv run --locked --group ingest python -m ingest.load_source_documents` to validate the manifest and refresh catalog metadata in one transaction. Empty inputs, duplicate accessions and mismatched manifest counts stop the load. An indexed filing with different text or identity requires separate replacement.

Run `uv run --locked --group ingest python -m ingest.pipeline --ticker AAPL` to verify and fill gaps for Apple, or omit the filter to process all filings. The optional `--test-one` writes or verifies only position zero of the first matching filing. Run again without that option to finish. Existing matching chunks keep their IDs. Missing positions and null vectors consume embedding quota. Each filing commits separately, so a failure leaves previously completed filings intact.

A conflict in position, text or recorded embedding model stops the import. Legacy vectors without model metadata cannot establish their original model. Review provenance before combining them with new vectors. The destructive `--force` operation has been removed. Never delete chunks to fix a count mismatch because saved citations reference their IDs.

## Replacing one indexed filing

Use this workflow when regenerated Markdown or a new chunker changes existing passages. Keep the previous Markdown and manifest for recovery. Deploy the version-aware readers everywhere before staging data. Apply migrations through `873ff321ca56` in the intended database. Check free storage for both versions and their vector indexes. Retained chunks continue to occupy space.

1. Identify the current document UUID and independently verify its expected chunk count against the original import record. Check that the local manifest identifies the same accession, company ticker, fiscal year, form, filing date and source URL. Verify the embedding model from the original ingestion records. Equal vector dimensions alone cannot establish model identity.
2. From `backend/`, prepare one candidate using the current document UUID and expected count. This step consumes Gemini quota for the entire replacement filing. If legacy rows lack a model tag, supply `--legacy-model` only when the original model is independently confirmed. Stop if its identity is unknown.

   ```bash
   uv run --locked --group ingest python -m ingest.replacement prepare "$CURRENT_ID" --expected-count "$EXPECTED_COUNT"
   ```

3. Save the returned UUID as `TARGET_ID`. The candidate is hidden from search. Compare its content, row positions, totals, units and vector count with the intended input. Verify existing citations still open the original text. Avoid editing filing metadata during review. Use this read-only query with the two IDs in your SQL client.

   ```sql
   SELECT s.id, s.accession_number, s.metadata ->> 'retired_index' IS NULL AS active,
          count(c.id) AS chunks, count(c.embedding) AS embedded,
          min(c.chunk_index) AS first_position, max(c.chunk_index) AS last_position
   FROM source_documents s LEFT JOIN document_chunks c ON c.document_id = s.id
   WHERE s.id IN (:current_id, :target_id)
   GROUP BY s.id;
   ```

4. Switch only after review. The command locks both versions, verifies their saved fingerprints, model, dimensions and positions, then changes visibility in one transaction. Search uses the active version. Historical citations resolve through their original chunk IDs.

   ```bash
   uv run --locked --group ingest python -m ingest.replacement activate "$CURRENT_ID" "$TARGET_ID"
   ```

5. Check dense and keyword search, an older saved answer and a new citation. If recovery is needed, reverse the two IDs. Restore matching local inputs before resuming ordinary imports.

   ```bash
   uv run --locked --group ingest python -m ingest.replacement activate "$TARGET_ID" "$CURRENT_ID"
   ```

A stale or modified version fails verification. Inspect the discrepancy before retrying. Neither activation nor recovery calls the embedding provider. Keep both versions and version-aware readers in place. The migration blocks downgrade while retained versions exist.
