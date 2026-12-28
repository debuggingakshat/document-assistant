# Citation and evidence checks

The [orchestrator](../chat/orchestrator.py) supplies the [validator](validator.py) with the structured answer, passages collected during this turn and whether the route requires filing evidence. An empty search result still leaves the filing requirement in force. An ordinary filing answer needs a verified citation. A response that reports insufficient evidence can explain the gap.

## How the agent selects evidence

The agent receives a JSON object for each retrieved chunk. Its excerpt keys start at `@1` in each chunk. A model can select one key or supply a continuous quote directly. The backend resolves keys only against the specified chunk before checking the draft and again on the final attempt. An unknown key produces an empty excerpt and fails verification. Normal validation still checks the quoted words, figures, issuer, period and surrounding qualifications.

The model returns ordered claims with integer `citation_ids` and source definitions with integer `citation_id`. Every claim requires an explicit list. Use `[]` for uncited text. The backend renders each claim and its references into the existing Markdown format before draft and publication checks. IDs must be positive signed 32-bit integers. The backend preserves the supplied IDs, including repeated references across claims. It never pairs claims with sources by position. When every referenced ID has exactly one definition and at least one ID is used, the draft resolver discards surplus definitions if all IDs are unique. Missing, duplicate and wholly unlinked mappings still fail verification. Each model definition requires a nonblank excerpt key or quote. Unknown keys fail verification without borrowing text from another chunk.

For Apple product sales, a calculated share requires a single dated Markdown table with all five product rows and a total net sales row. The amounts must sum to the total in the requested column. The backend checks the claimed percentage with integer arithmetic rounded to the displayed precision. A causal connector can be restored to the original filing wording when the rest of the sentence matches. The complete source sentence still has to pass publication validation.

The amount parser excludes SEC identifiers such as Item 1B and Rule 10b-5 from both claims and evidence. Real amounts alongside those identifiers still require matching support.

An unresolved reference to a segment or division prompts a local clarification before search. A partial urgency comparison with two verified years for one issuer can use the existing correction attempt. The publication check removes urgency conclusions without two distinct cited filing years per issuer, including any years named on the conclusion. It revalidates the remaining claims and references. The final answer labels remaining comparison gaps and marks other cited partial responses explicitly.

## What the checks cover

1. [Marker rules](evidence.py) match inline references such as `[^1]` to unique citation definitions. Malformed markers, unmatched references and unused definitions produce errors.
2. Each definition must identify a registered chunk with the matching ticker and filing year. A neighboring passage cannot supply a quotation for that ID.
3. The validator matches a contiguous excerpt after normalizing whitespace. Boundary checks guard against dropping signs, currency symbols and parts of numbers. When matching reported figures, a minus sign or accounting parentheses mark a negative amount, including percentages written as (12)% or (12%). The check treats directly labeled losses as negative amounts in prose and table rows. It rejects opposing movement words next to the same figure, such as “rose by” versus “fell by”. A neutral figure alone does not establish direction. For prose, direct negations and recognized subjects are checked within individual clauses so equal figures cannot freely substitute across sales and expenses. The validator checks up to 100 characters before a numeric excerpt for omitted negation. Complex sentences, indirect language and ambiguous subjects still require review. For example, quoting `$201` from `$201,183` fails.
4. Evidence rules check recognized claims, issuer attribution, figures, selected calculations and causal language. For a detected causal assertion the validator looks for the sentence in both the citation and its source, with a specific exception for explaining a gap in causal evidence.

In strict mode an error replaces the draft with a withholding message. The publication path discards the failed draft's citations and suggestions. A fixed explanation identifies one failed check (citation, figure, causation or missing inline support) and suggests a narrower question. A rejected citation takes priority because it can also leave a figure unsupported. History reconstructs the message from a known reason code. Unknown or absent codes get the generic message. Public snapshots include only the message, without the code or validation details. Passing these checks cannot establish that every claim is complete or that a quote supports the analyst's interpretation. Compare the cited row, period and scale with the filing.

## Diagnosing rejected citations

The existing draft retry groups rejected definitions by correction. Each hint names up to five distinct validated markers in encounter order and counts any additional markers. Invalid labels receive generic advice. Excerpt hints distinguish empty quotes, missing text, incomplete words or figures, lost qualifications and missing table context. Only validated marker labels appear in hints. For missing definitions the retry identifies up to five distinct valid inline markers in numeric order. Malformed or out-of-range markers receive generic format guidance. Validation still checks every marker. When verified sources fail to cover a claim’s issuers, the retry names the missing covered tickers and up to five verified markers on that claim. This is a claim error and does not count as a rejected source definition. Repeated definitions still count separately in diagnostics. Publication rechecks the revised answer against the same rules.

Cited questions and recognized statements of missing evidence do not satisfy comparison requirements. For clauses that name issuers and are joined by “but”, “whereas” or “while”, each clause uses only its own topics and markers. The same rule applies across a series of named claims separated by a comma, em dash, en dash or “and” immediately after a citation. Single or double asterisks or underscores around a citation marker, a group of adjacent, space-separated or comma-separated markers, or a conjunction preserve these boundaries when the opening and closing markers match. Parentheses around a citation or citation list preserve the same boundaries, even when emphasis wraps the entire parenthesis pair or individual markers use different styles. When an em or en dash closes a list of suppliers or contract partners, the last partner remains a counterparty. A comma, dash or “and” before another citation keeps both markers on the same claim, including lists ending in “, and”. A shared subject such as “Apple and NVIDIA” stays together. Place citations beside each claim. Markers grouped at the end support only the final clause in a separated series. When at least two clauses name issuers or at least two carry verified citations, each clause uses only its own markers. Otherwise the sentence stays together, so a gap can still exclude the whole sentence. When a claim names covered issuers, only their citations count toward comparison coverage for that claim. A joint statement can support both issuers. A company mentioned only in a phrase such as “partnership with NVIDIA” or “purchases from Apple” does not earn comparison credit. This check covers single-word partner names and tickers, including lists separated by commas or “and”. Recognized suffixes include Corporation, Corp, Incorporated, Inc and LLC, with an optional preceding comma. After “Inc.” or “Corp.”, a continuation on the same line or after one line wrap starting with a lowercase English letter or the word “and” stays in the statement. Single or double asterisks and underscores around the company name or continuation do not interrupt this check. Claim attribution recognizes paired underscore emphasis and preserves underscores within identifiers. This keeps the issuer with its reporting verb and prevents a quote from ending before a qualification. Blank lines and other capitalized sentence starts retain the normal boundary. A following reporting verb keeps the next issuer outside the list. Partner names are excluded before resolving direct references. If only partners are named and no reporting issuer can be resolved, the clause receives no comparison credit. Direct references such as “its capex”, “it reported” and “the company” inherit a single preceding issuer. Explicit company names take priority. Other unnamed claims use citation attribution. The rule extends to adjacent sentences on the same line. Questions, line breaks and sentences with multiple issuers clear the preceding issuer context.

When a citation fails, the existing retry includes comparison gaps detected from verified citations even if the draft already acknowledges partial coverage. A valid partial answer does not trigger another request. Rejected quotes cannot satisfy a requested topic. If all quotes fail, the retry still lists the missing comparison requirements. An explicit abstention without citations keeps its original message. This adds no extra model request.

If a provider fails during citation repair, a fresh run receives the passages and general evidence instructions. Marker-specific feedback stays with the run that saw the rejected draft. The shared request budget and final validation still apply.

Look for the structured event `citation_rejected`. A `draft` event can precede a successful correction. Use `publication` to identify final rejections, and `offline` for standalone validator checks. The phase identifies the caller, even when a local test simulates publication. Each event reports the number of verified citations and counts the first failed check for each rejected definition. Two definitions with the same label count twice. A single answer can therefore have several failures.

| Reason | Check |
| --- | --- |
| `invalid_label`, `duplicate_label`, `unused_label` | Marker format, uniqueness and use in the answer |
| `unknown_chunk`, `issuer_mismatch`, `filing_year_mismatch` | Retrieved chunk identity, issuer and filing year |
| `empty_excerpt`, `excerpt_not_found` | Alphanumeric content and continuous text after whitespace normalization |
| `excerpt_boundary` | Matching text cuts a word, sign, currency symbol or number |
| `cropped_qualification` | The excerpt omits nearby context such as a bound, unit or forecast qualifier |
| `missing_table_context` | The excerpt drops a required local table heading or label |

The event excludes raw errors, answers, labels, chunk IDs and source text. Keep these counts internal. The user-facing reason stays `citation`. Unmatched inline references without a rejected definition and downstream figure errors are separate checks. Run the validator and agent contract tests with synthetic fixtures before considering another live evaluation.

## Estimates and bounds

The validator compares common qualifiers immediately before figures, including approximate values, strict inequalities and inclusive bounds. An exact figure may be described as approximate at the same value. An estimate cannot establish an exact figure. A quoted excerpt cannot drop a recognized leading qualifier. The validator also checks trailing qualifiers such as “or more” and “or less”. It keeps both endpoints of common financial ranges together, including “between 10% and 12%” and “$100–120 million”. Excerpts must retain both endpoints and any recognized trailing bound. An estimated range cannot support an exact range. The check recognizes estimates before “between” or “from”, within a range or after it. It treats these estimates as applying to the range as a whole. Other bounds must match in meaning and position. Indirect wording and complex ranges still need review.

## Currency codes, symbols and quoted units

For individual figures, explicit currency symbols must agree in prose and in the selected row and year of a table. A matching amount in another cell cannot override a conflicting symbol. For a bare table amount, the validator looks for a recognized code in the row label, then the section, table header or colon-ended caption. Flattened cells use the row label and local heading. An explicit cell currency takes precedence. Multiple codes at the same level cannot establish a specific currency. If no code or symbol is present, the check still allows a match. Include the currency heading in the excerpt. The validator rejects table excerpts that omit a recognized local currency or scale heading (in thousands, millions, billions or trillions) in the same chunk, including ambiguous repeated rows. For imported cells, the validator checks the assembled excerpt after restoring a unique scale heading when possible. It cannot recover a heading from a different chunk.

For ranges, the validator compares currency symbols at both endpoints. A single symbol applies to both, so “€10–12 million” can support “€10 million to €12 million”. A range without a symbol cannot establish a specific currency. The validator recognizes USD, EUR, GBP, JPY, CNY, INR, CAD, AUD, NZD, HKD, SGD and CHF before a figure or after its scale. It matches €, £ and ₹ with EUR, GBP and INR respectively. A bare $ or ¥ cannot identify a specific code. An explicit suffix such as CAD in “$100 CAD” disambiguates the symbol. No conversion is performed. Numeric excerpts must retain recognized units such as “million” and “bps” even for individual figures.

## Rate units

The validator matches percent with %, percentage points with pp, and basis points with bp or bps. It checks the reported number and unit together in prose, ranges and table cells. A bare cell can inherit a rate from a quoted label such as “Margin (%)” or a caption such as “Changes in basis points:”. The cell’s own unit takes precedence. A bare number with no recognized rate heading cannot establish a rate. Use the filing’s original unit even when an equivalent conversion exists. For example, a quotation reporting 100 basis points cannot directly verify a claim stated as 1 percentage point.

## Scale in tables

The validator recognizes “thousand” and the abbreviation K. It treats a standalone 10K as a possible filing reference while retaining $10K and range endpoints. For Markdown and flattened tables, the validator checks the scale of the selected row and period. An explicit cell unit takes precedence over the row label, which takes precedence over the local heading. A change from millions to billions in a later table therefore matters even when both tables report the same digits. These checks compare reported units without converting values.

## Forecasts in prose

For numerical prose claims, the validator compares direct forecast language in the claim and cited clause. A projection can support a clearly labeled projection. It cannot establish reported revenue. The validator checks for omitted forecast wording within the same 100-character context used for other qualifiers. Direct comparisons such as “Revenue was $80 million versus projected revenue of $100 million” are checked on each side. A difference such as “$80 million below forecast” does not establish actual revenue of $80 million. More complex comparisons and indirect predictions still need review.

## Units in year columns

A Markdown year header can include a parenthesized rate, currency code or scale, such as `FY2024 (%)` or `2023 (EUR millions)`. Keep the header in the excerpt. A cell’s explicit unit takes precedence, followed by its column and then its row context. Dated claims require a unique year and a matching row width. For reported figures, the validator accepts actual or reported year labels such as `2024A` and `FY2024 (Actual)`. It excludes recognized forecast columns such as `2024E`, `2024F` and `2024 (forecast)`, including for undated claims. Forecast captions, section labels and row labels also prevent projected values from supporting reported results in Markdown and flattened tables. Keep these labels in the excerpt. A later actuals section can supply reported figures. This check does not validate projections or interpret arbitrary multi-level headers.

## Partner mentions in filing statements

A sole reporting issuer can support a statement ending in a recognized partner name or list when the complete sentence matches both its verified excerpt and the original passage under sentence normalization. Possessives, trailing clauses, paraphrases and joint reporting claims retain the ordinary issuer checks. The partner mention gives no comparison credit for the partner’s own activity.

## Missing inline evidence

The single retry receives up to five distinct inline corrections in reading order across uncited claims and issuer mismatches. Repeated advice uses one slot. For an uncited claim the guidance identifies the claim, list item or table row and any recognized issuers. The retry must cite supporting evidence there or omit the claim. It receives no suggested source from a neighboring sentence.

## Causal claims

For unsupported causal claims, the existing retry identifies up to five verified markers across the affected claims. It asks for the full filing sentence with qualifications and negation intact or removal of the causal link. The hint contains no draft or filing text.

## Comparison measures

Coverage checks use the same emphasis handling for the question, claim and verified excerpt. For example, asking for `_capex_` or `capital *expenditures*` still requires capital expenditure evidence. Paired single asterisks can emphasize individual words in a measure. The same formatting rules apply when identifying missing evidence, partner names and references such as “its”. The original answer, markers and excerpts stay unchanged. An identifier such as `annual_capex_estimate` does not establish coverage.

## Figures across years

When a figure fails verification, the existing retry identifies up to five verified markers on affected claims in numeric order. The hint asks for a check of amounts, signs, units, measures and years without repeating private values. A marker identifies a claim to review. It does not establish that every source on that claim is wrong.

When a claim compares multiple years, pair each reported amount with its year in alternating order, such as “$100 in FY2023 and $120 in FY2024”. A range followed by an unpaired list of amounts fails verification. The validator checks these pairs against recognized flattened cells and Markdown year columns, including percentages. For recognized Apple, Amazon and Alphabet categories, the row label must match the claim. A recognized measure such as operating income cannot use a figure from an unrelated or unrecognized detail row. A bare total needs a matching year-table heading, flattened group label or caption. For a recognized financial measure, product and segment rows must name the measure or inherit it from a matching local caption, column heading or section row. A segment label by itself cannot distinguish sales from operating income. Put separate categories on separate lines. A dated Markdown claim needs a unique matching year column in the quoted header and a supporting row with the same column count. An undated claim still needs a matching row. The citation filing year cannot substitute for a missing column heading. Unrecognized labels, complex headers and free-form prose still need review.

## Imported filing tables

The model receives the cited chunk itself. Streaming and history both show the cited chunk alone. A selector such as `@2..@4` resolves to the original continuous span within that chunk, preserving intervening text and line breaks. When a model separates complete flattened table cells with spaces or ellipses, the validator requires each cell to occur exactly once in the same chunk and in order. It uses the contiguous source text including intervening rows. A missing, changed or ambiguous cell fails verification.

Some imported tables lose their unit heading. For matching document candidates the retriever reads stored filing Markdown in one batch. An unambiguous match on row name, year and value can restore a scale in the section label. Quoted text stays separate. This check covers common financial tables with explicit year columns. It does not establish arithmetic accuracy or general semantic entailment.

## Calculated revenue increases

The validator recognizes a three-line revenue increase with two cited consecutive-year totals and a labelled subtraction. It requires the same issuer, scale and input amounts, then checks the positive difference using integer arithmetic. Both reported inputs still pass through the normal evidence checks. This narrow check does not verify arbitrary formulas.

Run offline tests from `backend/` with `uv run --locked --group ingest pytest -m "not integration" tests/grounding`.
