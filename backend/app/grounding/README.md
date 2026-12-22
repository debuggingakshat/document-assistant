# Grounding Safety Engine — Document Assistant

The validator checks the citations supplied with an answer against the passages retrieved for that turn. A matching quote establishes where the text came from. It does not prove that every claim has supporting evidence or that a calculation is correct.

---

## Architecture & Validation Flow

```mermaid
flowchart TD
    subgraph Input ["Context & Model Output"]
        CTX[Retrieved Passages\nfrom Supabase pgvector + tsvector]
        ANS[PydanticAI GroundedAnswer\nMarkdown text + CitationItem list]
    end

    subgraph Validator ["GroundingValidator Gates"]
        GATE1{Gate 1: Provenance Check\nAre all chunk_ids in retrieved context?}
        GATE2{Gate 2: Entity Check\nDo ticker and filing year match?}
        GATE3{Gate 3: Marker Sync\nDo in-text footnotes match citations?}
        GATE4{Gate 4: Snippet Verifier\nDoes quoted text appear in chunk?}
    end

    subgraph Decision ["Validation Decision"]
        VALID[Validation Passed\nVerified Citations linked & stored]
        FAIL_CLOSED[Validation Failed\nWithhold draft and return insufficient evidence]
    end

    CTX --> GATE1
    ANS --> GATE1

    GATE1 -->|Pass| GATE2
    GATE1 -->|Fail: Hallucinated UUID| FAIL_CLOSED

    GATE2 -->|Pass| GATE3
    GATE2 -->|Fail: Company Mismatch| FAIL_CLOSED

    GATE3 -->|Pass| GATE4
    GATE3 -->|Fail: Missing or ambiguous evidence| FAIL_CLOSED

    GATE4 -->|Pass| VALID
    GATE4 -->|Fail| FAIL_CLOSED
```

---

## The 4 Verification Gates

### Gate 1: Chunk Provenance Check (Anti-Hallucination)
- **Problem**: Large language models may fabricate source passage identifiers or hallucinate database IDs.
- **Enforcement**: The validator maps every `citation.chunk_id` against the set of `chunk_id`s genuinely retrieved and provided in the current session context.
- **Outcome**: If an answer cites a `chunk_id` that wasn't retrieved, validation **fails closed** (`is_valid = False`).

### Gate 2: Entity & Ticker Consistency
- **Problem**: In multi-company comparisons (e.g. comparing AAPL and MSFT), models can accidentally attribute a Microsoft passage to Apple.
- **Enforcement**: The ticker must match ignoring case. The fiscal year must identify the source filing, even for a comparison column from another year.
- **Outcome**: Prevents cross-company attribution errors.

### Gate 3 — Inline evidence

Both chat paths pass the filing intent to the validator, including follow-up requests and searches with no results. A substantive filing answer needs a verified inline citation. Definitions, utilities and genuine refusals may be uncited. A refusal still goes through marker and claim checks.

Each `[^n]` must resolve to one definition and each definition must be used inline. The index is a positive decimal PostgreSQL integer without leading zeros. A source can be referenced repeatedly. Duplicate definitions are ambiguous and both are excluded.

The validator scans sentences and table rows for covered issuer names, financial figures and reporting language. When it detects a claim, it checks for a local marker and compares named issuers with the cited tickers. These checks are heuristics. They can miss unusual wording and cannot determine whether a quotation logically supports an interpretation.

### Gate 4: Lexical Snippet Verification
- **Problem**: Misquoting numbers or metrics (e.g. turning $201 million into $201 billion).
- **Enforcement**: The entire quote must occur in the cited chunk after collapsing whitespace. Neighboring chunks cannot supply the quote. Blank quotes, clipped financial numbers and changed text fail verification.

When a cited draft fails validation, the agent may request one correction within the existing turn budget. When final strict validation fails, both chat paths withhold the draft, citations and suggested follow-ups. The saved response explains that the evidence could not be verified. A valid quote is preserved even if it contains no digits.

---

## Edge Case Handling

| Scenario | Behavior | Example |
| :--- | :--- | :--- |
| **Direct Metric Extraction** | Full validation across all 4 gates | Citing Apple iPhone net sales of $201,183M with `[^1]` |
| **Unproven Causation (Client Brief Q10)** | Refuses to extrapolate beyond filing text | Does GenAI improve Amazon margins? Discloses that management notes impacts are *"difficult to isolate and quantify"* |
| **Insufficient Evidence** | May omit citations for a statement of missing evidence | *"Based on the available 10-K filings, this is not disclosed."* |
| **Out-of-Scope Request** | May omit citations when declining advice | *"As Meridian Research's Document Assistant, I cannot provide trading recommendations or stock picks."* |

---

## Data Structures

```python
class CitationItem(BaseModel):
    chunk_id: uuid.UUID
    citation_label: str  # e.g. "[^1]"
    ticker: str
    company_name: str
    fiscal_year: int
    filing_type: str = "10-K"
    section: str
    snippet: str  # verbatim quote supporting the claim

class GroundedAnswer(BaseModel):
    answer: str
    citations: list[CitationItem]
    has_sufficient_evidence: bool = True
    refusal_reason: str | None = None
```

---

## Usage Example

```python
from app.grounding.validator import GroundingValidator

validator = GroundingValidator(strict=True)

# Validate answer against retrieved context
result = validator.validate(
    answer=grounded_answer,
    retrieved_passages=retrieved_passages,
)

if result.is_valid:
    print(f"Verified {len(result.verified_citations)} citations successfully.")
else:
    print(f"Grounding violations detected: {result.errors}")
```

### Imported filing tables

The model receives the cited chunk itself. The source viewer can also show neighboring context. When a model separates complete flattened table cells with spaces or ellipses, the validator requires each cell to occur exactly once in the same chunk and in order. It uses the contiguous source text including intervening rows. A missing, changed or ambiguous cell fails verification.

Some imported tables lose their unit heading. For matching document candidates the retriever reads the original filing Markdown in one batch. An unambiguous match on row name, year and value can restore a scale in the section label. Quoted text stays separate. This check covers common financial tables with explicit year columns. It does not establish arithmetic accuracy or general semantic entailment.

### Calculated revenue increases

The validator recognizes a three-line revenue increase with two cited consecutive-year totals and a labelled subtraction. It requires the same issuer, scale and input amounts, then checks the positive difference using integer arithmetic. Both reported inputs still pass through the normal evidence checks. This narrow check does not verify arbitrary formulas.
