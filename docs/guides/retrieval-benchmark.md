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
