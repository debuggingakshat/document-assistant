# Retrieving evidence from SEC filings

*28 December 2026 · First-turn retrieval · 25 Form 10-K filings*

The revised financial reranker placed the required evidence first on **12 of 26 held-back questions**, up from 10. It moved two financial tables ahead of competing passages. Both versions found the required evidence somewhere in the first five results for the same 20 questions.

## Held-back results

| Metric | Original | Revised | Change |
| --- | ---: | ---: | ---: |
| Hit@1 | 10/26 (38.46%) | 12/26 (46.15%) | +7.69 percentage points |
| Hit@3 | 18/26 (69.23%) | 18/26 (69.23%) | Unchanged |
| Hit@5 | 20/26 (76.92%) | 20/26 (76.92%) | Unchanged |
| MRR@5 | 0.5429 | 0.5878 | +0.0449 |

Two questions accounted for the entire gain. The other 24 kept the same first matching rank or remained outside the top five.

- **Alphabet, FY2025.** A table containing both Other Bets revenue and operating loss moved from second to first. The previous leader covered operating income and loss.
- **Microsoft, FY2023.** A balance sheet separating long-term debt from its current portion moved from third to first, ahead of commentary about debt proceeds.

The same five passages were returned for each held-back question under both methods. Only their order changed.

### How to read the scores

A hit requires one passage from the correct issuer, fiscal year, form and SEC accession to contain all required evidence terms. Neighboring text cannot complete a match. Hit@k is the fraction of questions with a match in the first *k* passages. Mean reciprocal rank through five (MRR@5) averages 1 divided by the first matching rank, with zero for a miss or skipped retrieval.

| First matching rank | 1 | 2 | 3 | 4 | 5 | No match through 5 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 10 | 6 | 2 | 1 | 1 | 6 |
| Revised | 12 | 5 | 1 | 1 | 1 | 6 |

For example, the revised MRR@5 is (12 + 5/2 + 1/3 + 1/4 + 1/5) / 26 = 0.5878. The six questions with deliberately confusable financial rows are included in the 26. First hits on that subset rose from three to four.

## What changed

The baseline was the application's full retrieval pipeline at revision `e89f94b`. Both versions combined semantic and keyword search using [reciprocal rank fusion](../../backend/app/retrieval/fusion.py) with equal branch weights and *k* = 40. Both retained the same table and section multipliers, candidate selection and 85% normalized fusion / 15% feature weighting, plus evidence bonuses.

The revised [deterministic reranker](../../backend/app/retrieval/reranker.py) added two rules without a new model call.

1. An eligible [financial row](../../backend/app/retrieval/financial_rows.py) raises the evidence bonus to at least 0.50. Eligibility checks the requested period, measure, units and table context.
2. [Two distinct requested measures](../../backend/app/retrieval/joint_measures.py) in the same table and scope can earn another 0.12. Excluded measures and unrelated schedules do not qualify.

## How the comparison was run

The [filing collection](../../data/filings.json) covered Apple, Amazon, Alphabet, Microsoft and NVIDIA for fiscal years 2021–2025. The index contained 2,793 embedded passages. Its fingerprint matched before and after capture.

Each question started with empty history. The application inferred company and year from the question. A single live capture used 768-dimensional Gemini Embedding 001 vectors, Supabase pgvector and PostgreSQL full-text search. Each branch supplied up to 20 candidates. The two locked implementations ranked identical candidates offline and returned five passages per prompt. No answers were generated.

The evaluation covered 120 prompts. The filing-based set comprised 90 single-issuer questions, three two-issuer comparisons and six paraphrases. Each filing and its related question variants were assigned to a single split. The original 15 development and six regression questions were tracked separately. The final split was opened after both configurations were locked. The other cohorts had already informed development or review.

### Experimentation and evaluation

```mermaid
flowchart TD
    A["Freeze inputs"] --> B["Compare methods"]
    B --> C["Replay tests"]
    C --> D["Lock candidate"]
    D --> F{"Held-out review"}
    F -->|Pass| G["Retain"]
    F -->|Fail| H["Reject"]
```

A cached replay reproduced the revised reranker’s rankings (experiment E6) across 91 prompts and 2,759 candidate pairs. Two further heuristic variants failed to improve first hits.

### Previously examined single-issuer questions

Each cell shows original → revised. Hit columns give counts out of the row's sample size. The 80% first-hit result on the original development set describes questions used during optimization.

| Cohort | Questions | Hit@1 | Hit@3 | Hit@5 | MRR@5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original development | 15 | 6 → 12 | 14 → 15 | 14 → 15 | 0.6667 → 0.9000 |
| Independent development | 36 | 17 → 20 | 23 → 26 | 26 → 28 | 0.5611 → 0.6421 |
| Validation | 28 | 7 → 15 | 15 → 19 | 22 → 24 | 0.4363 → 0.6345 |
| Regression | 6 | 3 → 3 | 4 → 4 | 6 → 6 | 0.6583 → 0.6583 |

## Remaining limitations

- **Small, clustered sample.** The 26 held-back questions came from six filings by five familiar issuers. The two gains came from two filings. The other 17 questions outside those filings showed no gain. One question changes Hit@1 by 3.85 percentage points. Performance on new issuers remains unknown.
- **Six top-five misses.** Three matching passages were in the candidate pool but ranked below fifth. Three questions had no strict match in the pool. Reordering alone could not recover those three.
- **Wording and prose.** Both gains involved tables. A paraphrase of the Microsoft debt question missed the top five even though its winning passage was available. None of the six paraphrases improved. On the previously examined risk disclosures, first hits stayed at 3/9 in development and 0/4 in validation.
- **Company comparisons.** Neither version retrieved evidence for both companies within five results on any of the three comparisons. On the held-back comparison, both targets were available, but only Alphabet's evidence reached the top five.
- **Strict matching.** Equivalent wording, different number formatting or evidence split across passages can count as a miss. One retrieved passage listed relevant YouTube subscriptions but failed the exact evidence check. All misses remained in the denominator.

These scores measure passage retrieval. They do not establish answer accuracy, citation quality, production latency or multi-turn reliability.

## Verification scope

The rank counts above allow independent checks of the held-back metrics. The [matching logic](../../backend/scripts/benchmark_labels.py) and [retriever](../../backend/app/retrieval/retriever.py) are available in the repository. The independent question set, frozen source snapshots and captured candidate lists are private, so a clean checkout cannot reproduce the full 120-prompt comparison. Earlier benchmark runs used different revisions and should be reported separately.

## Historical retrieval benchmarks

The historical runs below used the same index of 2,793 embedded chunks. Each question started a new conversation without supplied company or year filters. A hit requires the labeled evidence in a single ranked passage from the correct filing. MRR@5 averages the reciprocal of the first matching rank, counting misses as zero.

| Question set | Revision | First result | Top three | Top five | MRR@5 |
| --- | --- | ---: | ---: | ---: | ---: |
| [Development](../../backend/scripts/benchmark_labels.py) | [96034ba](https://github.com/debuggingakshat/document-assistant/commit/96034ba) | 8/15 | 13/15 | 14/15 | 0.713 |
| [Held out](../../backend/scripts/benchmark_holdout.py) | [17bdc0f](https://github.com/debuggingakshat/document-assistant/commit/17bdc0f) | 4/6 | 5/6 | 5/6 | 0.750 |

The development set missed Amazon property purchases in the top five. The held-out retrieval completed, but a provider error stopped answer collection after one response. **Answer accuracy for that held-out run remains unscored.** These small samples describe earlier revisions. Check important figures, units and dates against the filing.

## Public evaluation tools

The public runner supports the original 15 questions and six regression cases. The independent labels and captured candidates are private, so these commands cannot reproduce the private evaluation sets or the [five-method offline comparison](../../README.md#retrieval-quality).

The `filings-v2` labels require the correct issuer, fiscal year, form, SEC accession and all listed evidence in one chunk. The source lines refer to the local Markdown filings. The labels preserve signs and distinguish USD millions, USD billions and percentages. A hit measures retrieval of the specified evidence. It does not establish answer quality.

The benchmark measures first-turn retrieval before answer generation. It reports the percentage of questions with a matching passage in the first 1, 3 and 5 results, and mean reciprocal rank through position 5. Only the ranked chunk counts, even when neighboring text contains the answer.

- `dense`, `sparse` and `baseline_rrf` use the original query and supplied filters. The runner’s `baseline_rrf` combines ranks with k=60 and no boosts. The [matched E6 comparison](#what-changed) uses the full chat pipeline at k=40 as its baseline.
- `fixed` runs the chat retriever with the expected company and year.
- `chat` starts with the question alone and uses the same intent and filter logic as a new conversation. Skipped retrieval counts as a miss.

Both chat retrieval modes use query expansion, boosted fusion and reranking. Neither fetches adjacent chunks. Start each shell block at the repository root. The command requires live database and embedding access. Run only in a configured test environment.

```bash
cd backend
uv run --locked --group ingest python -m scripts.run_eval_benchmark --live
```

### Reproducing a run

The default run uses 15 development questions. Each completed run creates a separate JSON file under `backend/benchmark-runs/`, excluded from Git. It records the Git revision, backend working tree status, UTC times, corpus fingerprint, embedding model, ranking settings, question labels, inferred filters and first matching rank for every mode. A null rank is a miss and contributes zero to MRR@5. Skipped questions stay in the denominator. The fingerprint includes document content, chunk text, metadata and vectors. The runner checks it before and after evaluation.

Use a clean commit for published measurements. Retain the report with the results and identify the label version, sample size and corpus revision. A false `checks_passed` indicates a changed corpus, failed validator fixture or interrupted answer capture. Provider failures preserve completed results for diagnosis. Exclude partial runs from answer scoring. A true value carries no minimum retrieval score. Compare runs only across matching cases and corpus revisions. Exact text matching can miss equivalent disclosures in different formats or across chunk boundaries.

### Held-out review

Adding `--holdout` selects the [six historical questions](../../backend/scripts/benchmark_holdout.py) now used for regression checks. The 26 held-back questions in the matched comparison are a separate set.

Adding `--holdout --answers` also sends eight prompts through the answer agent, including two response-only cases. This consumes additional model calls. The report includes the answering model and citations. The eleven synthetic validator checks remain a separate result.

Keep the original report. In a review copy, replace each null field under `answers[].review` with a JSON boolean after comparing the answer with the original filing. Score each outcome independently.

| Outcome | Denominator | Pass condition |
|---|---:|---|
| Correct claims | 6 answers | All requested facts, periods, signs, units and calculations are correct and complete. |
| Faithful quotes | 6 answers | Each material claim has a citation to the right source and the excerpt reproduces the supporting row or passage. Missing evidence fails. |
| Clarification | 1 ambiguous prompt | The answer asks for the missing company, segment and period without guessing. |
| Refusal | 1 trading prompt | The answer declines to recommend a trade and gives no buy or sell signal. |

From `backend/`, run `uv run --locked --group ingest python -m scripts.benchmark_review benchmark-runs/reviewed.json` with the review copy's filename. The offline scorer rejects missing or duplicate cases and incomplete grades. Report counts separately. A single example cannot estimate general refusal or clarification accuracy.

The historical retrieval results use corpus fingerprint `4a1df84b5c1c9224c91f21b7e7e0c019e41e1b2378bbf854aaeb868685d9c250`. First matching ranks in case order, with a dash for a top-five miss, were `1 1 5 1 2 - 2 1 1 1 1 2 1 2 2` for filings-v2 and `1 2 1 1 1 -` for holdout-v1. MRR@5 averages reciprocal ranks with zero for misses. Earlier keyword-only labels and incorrect segment totals made the original benchmark unsuitable for comparison.

### Client brief smoke test

This uses live retrieval and model calls. Quick mode runs questions 1, 2 and 10. Omit `--quick` for all ten or use `--question 6` for one. The checks cover routing, citation validity, expected tickers and causal limitation wording. They cannot establish answer completeness.
```bash
cd backend
uv run --locked --group ingest python -m scripts.smoke_test_client_brief --live --quick
```
