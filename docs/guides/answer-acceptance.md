# Answer acceptance benchmark

On 28 December 2026 UTC the Phase 10 candidate produced **0 complete answers on ten familiar financial research questions and 1 on twenty held-out questions**. Keep the candidate experimental. Its most promising result was better access to partial evidence on the familiar questions. The result falls below the proposed minimums of 5/10 and 8/20.

## What was measured

The benchmark exercised the local FastAPI streaming route in process, including authentication, retrieval, generation, validation, history and citation reads. It used live Supabase and Gemini with the existing E6 ranking configuration. Each question had one submission in a separate thread. The application could make up to two generation attempts under its existing budgets. All stream requests returned HTTP 200. The final stream events and saved messages determined the outcomes.

The same ten [client questions](../../backend/scripts/smoke_test_client_brief.py) ran in Phase 9.5 and Phase 10. The separately sealed holdout used 20 new questions about the same five issuers. Its templates were shared with a 20-question development set. Topics and issuer–metric pairs differed between development and holdout. This is an internal, project-authored evaluation on a fixed SEC corpus. It measures neither hosted Render latency nor performance on new issuers or external documents. The [retrieval benchmark](retrieval-benchmark.md) measures passage ranking separately.

## Results

| Outcome | Phase 9.5 familiar | Phase 10 familiar | Phase 10 holdout |
|---|---:|---:|---:|
| Questions | 10 | 10 | 20 |
| Automatic passes | 1 | 0 | 5 |
| Marked partial by the application | 1 | 6 | 0 |
| Withheld by the validator | 7 | 3 | 15 |
| Terminal stream errors | 1 | 1 | 0 |
| Complete after evidence review | 1 | 0 | 1 |
| Responses with citations | 2 | 6 | 5 |
| Exact excerpts after whitespace normalization | 19/19 | 33/33 | 22/22 |
| Median stream time | 40.2 s | 26.3 s | 22.6 s |
| Nearest-rank p95 | 63.6 s | 84.8 s | 33.9 s |
| Reported agent input tokens | 660,665 | 595,435 | 1,175,226 |
| Reported agent output tokens | 39,745 | 12,934 | 11,646 |
| Agent requests / tool calls | 41 / 20 | 33 / 13 | 63 / 27 |

The four automated outcome rows partition each set. Manual acceptance is a second assessment. Completion requires relevant evidence, correct entity and period, all requested components and no material unsupported assertion. A cited answer explaining why a requested inference cannot be established can qualify. A generic withholding notice cannot. A failed request stays in the denominator. Time runs from chat submission through the final stream record and excludes thread creation and later reads. Tokens reflect reported agent usage, which can omit failed calls, embeddings and auxiliary work.

The familiar acceptance rate fell by 10 percentage points. The only prior pass, a Microsoft comparison, became partial after an interrupted correction. The historical median fell by 13.9 seconds and the slowest turn rose by 21.2 seconds. Shorter and less complete answers can also be faster. A single run at each revision cannot isolate the effect of the implementation from model and provider variation.

### Held-out review

| Category | Automatic | Complete | Main finding |
|---|---:|---:|---|
| Financial calculations | 0/5 | 0/5 | Three figure failures and two inline citation failures |
| Temporal | 1/4 | 0/4 | Two excerpts and a limitation left the comparison implicit |
| Cross-company | 1/4 | 0/4 | Both cited filing years were wrong and one excerpt was only a heading |
| Risk | 2/3 | 1/3 | Apple privacy passed. A separate regulatory list exceeded its cited evidence |
| Causal | 1/2 | 0/2 | A correct limitation accompanied unsupported disaster details |
| Insufficient evidence | 0/2 | 0/2 | Both responses were withheld |

A single reviewer assessed each cited line as a unit. Support required the line’s factual content to follow from its own excerpts. Correct requested scope and question completeness were assessed separately. On this measure 25/27 familiar and 17/20 held-out lines were supported. All 55 excerpts appeared in their stored context, but a real excerpt can still be irrelevant or too broad. No held-out signed change reached publication. Accuracy on published signed changes is undefined.

Approximate 95% Wilson intervals for reviewed acceptance are 0–27.8% on the familiar set and 0.9–23.6% on the holdout. Shared templates and issuers limit independence. The intervals illustrate sample size uncertainty and do not establish population accuracy. The holdout has now been inspected and must be treated as seen in future experiments.

## Engineering findings

The candidate introduced source-bound decimal calculations, turn-specific reference IDs, recovery of independent statements, and stricter temporal and causal support checks. All 2,509 offline backend tests passed, with twelve integration tests excluded. The E6 replay matched all 91 cached rankings and 2,759 candidate pairs. These checks establish regression behaviour on the tested fixtures. They cannot establish live answer quality.

A separate post-run diagnostic supplied complete reference tables directly to the calculation layer. Three signed differences were numerically correct but inherited misleading subsection headings. Two tables were rejected because other rows mentioned per-share amounts. None of five compact or five synthetic linearized variants produced a target calculation. The live run did not retain rejected drafts or full intermediate prompts, so the diagnostic cannot identify the exact live failure sequence.

The next evaluation should require correct parent headings, applicable units and requested periods for every financial claim. Include actual retrieved table representations, reject heading-only evidence for detailed assertions, and verify every requested comparison before publication. Use a fresh holdout for any revised candidate.
