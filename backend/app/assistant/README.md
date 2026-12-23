# Document Assistant — Pipeline Architecture

The `app.assistant` package contains the core AI reasoning and synthesis engine for **Meridian Research's Document Assistant**.

It orchestrates between **hybrid document retrieval**, **PydanticAI agent reasoning with Gemini Flash**, **grounding safety verification**, and **database persistence with line-delimited response streaming**.

---

## End-to-End Pipeline Flowchart

```mermaid
flowchart TD
    subgraph Client ["Frontend Client & API"]
        USER["Analyst Prompt\n(e.g., 'What were Apple iPhone sales in 2024?')"]
        API["POST /api/chat\nFastAPI Endpoint"]
        STREAM["SSE Stream (AI SDK Protocol)\n0:text | 2:citations | d:finish"]
    end

    subgraph Step1 ["1. Orchestration & Heuristics"]
        ORCH["orchestrate_turn()\n(app.chat.orchestrator)"]
        HEUR["Heuristic Extractor\nTicker: 'AAPL' | FY: 2024"]
        USER_DB[("Save User Message\n(Supabase messages)")]
    end

    subgraph Step2 ["2. Concurrent Hybrid Retrieval ($0.00)"]
        POOL{"ThreadPoolExecutor\n(max_workers=2)"}
        FTS["Worker 1: Full-Text Keyword Search\nPostgreSQL tsvector + ts_rank_cd"]
        EMBED["Worker 2: Query Embedding\nLocal bge-base-en-v1.5 (MPS/CPU)"]
        VEC["Worker 2: Semantic Vector Search\nPostgreSQL pgvector (<=>)"]
        RRF["Reciprocal Rank Fusion (RRF)\nRRF_score = 1 / (60 + rank)"]
        EXPAND["Context Expansion\nFetch chunk-1 and chunk+1"]
    end

    subgraph Step3 ["3. PydanticAI Agent Reasoning"]
        PROMPT["System Prompt (instructions.md)\n+ Injected Retrieved Passages [^1]..[^5]"]
        GEMINI["Gemini 2.0 / 3 Flash\n(Google AI Studio free tier)"]
        TOOL_CALL{"Context Sufficient?"}
        SEARCH_TOOL["Tool: search_filings()\nRetrieve more 10-K passages"]
        READ_TOOL["Tool: read_chunk()\nInspect specific chunk text"]
        ANSWER["Structured Output\nGroundedAnswer Schema"]
    end

    subgraph Step4 ["4. Grounding Safety Validation"]
        VAL["GroundingValidator\n(app.grounding.validator)"]
        G1{"Gate 1: Provenance\nValid Chunk IDs?"}
        G2{"Gate 2: Entity\nTicker match?"}
        G3{"Gate 3: Markers\nFootnotes sync?"}
        G4{"Gate 4: Lexical\nSnippet quote match?"}
        DECISION{"Fail-Closed Check"}
        PASS["Verified Citations"]
        WARN["Append Grounding Alert\nFlag unverified claims"]
    end

    subgraph Step5 ["5. Persistence & Delivery"]
        ASST_DB[("Save Assistant Message\n(Supabase messages)")]
        CIT_DB[("Save Citations\n(Supabase message_citations)")]
    end

    %% Flow connections
    USER --> API
    API --> ORCH
    ORCH --> HEUR
    ORCH --> USER_DB
    HEUR --> POOL

    POOL --> FTS
    POOL --> EMBED
    EMBED --> VEC
    FTS --> RRF
    VEC --> RRF
    RRF --> EXPAND

    EXPAND --> PROMPT
    PROMPT --> GEMINI
    GEMINI --> TOOL_CALL
    TOOL_CALL -->|No| SEARCH_TOOL
    TOOL_CALL -->|Inspect| READ_TOOL
    SEARCH_TOOL --> GEMINI
    READ_TOOL --> GEMINI
    TOOL_CALL -->|Yes| ANSWER

    ANSWER --> VAL
    VAL --> G1 --> G2 --> G3 --> G4 --> DECISION
    DECISION -->|All Pass| PASS
    DECISION -->|Violations| WARN
    PASS --> ASST_DB
    WARN --> ASST_DB
    PASS --> CIT_DB
    ASST_DB --> STREAM
    CIT_DB --> STREAM
    STREAM --> USER
```

---

## Detailed Pipeline Breakdown

### 1. Ingestion & Pre-Retrieval Context Gathering
When an analyst submits a query:
1. **User Message Persistence**: The prompt is persisted in the Supabase `messages` table with role `user`.
2. **Metadata Heuristics**: Lightweight regex in `_extract_ticker_and_fy()` checks for known company tickers (`AAPL`, `NVDA`, `MSFT`, `AMZN`, `GOOGL`) and fiscal periods. A single year such as `FY24`, `FY2024` or `2024` stays exact even outside coverage. Multiple years leave the year filter open. “Latest 10-K” targets FY2025, the final year of the sample corpus.

### 2. Concurrent Hybrid Retrieval Engine (`app.retrieval`)
[Hybrid search](../retrieval/README.md) runs keyword and embedding searches in parallel. Fusion and heuristic reranking select the evidence. Neighboring text is for display only.

### Model selection and failure handling

The picker defaults to Gemini 3.5 Flash Lite. Requests without an explicit selection use the backend setting. Historical badges preserve the recorded model. Old 2.0 and 2.5 Flash selections resolve to 3.5 Flash Lite for new questions.

Answer generation has one 75-second deadline across at most two attempts. A 429 requires a provider delay of at most five seconds to retry the same endpoint. Missing models and transient server errors can use one alternative, respecting short cooldowns and stopping on longer waits. Configuration errors and research limits stop immediately. Optional titles have separate two-second attempts and only try an alternative on a missing model. Initial retrieval is outside the generation deadline.

### 3. Agent Reasoning with PydanticAI (`app.assistant`)
1. **System Prompt & Instructions**:
   - Loads Meridian Research compliance directives from [`instructions.md`](instructions.md): strict corpus grounding, refusal to infer causation without explicit filing attribution, and refusal of stock tips or price targets.
2. **Dynamic Context Injection**:
   - The system message carries the assigned route and correction instructions. Prior turns and JSON-encoded passages accompany the user question as untrusted data. Tool results use the same source records.
   - Trading advice requests recognized by the router get a local refusal. Only filing routes expose research tools, including when the first retrieval is empty.
3. **Autonomous Tool Loop**:
   - A filing turn allows two follow-up searches within a shared budget of six tool calls and eight model requests across retries and provider changes.
     - `search_filings(query, ticker, fiscal_year, top_n)`
     - `read_chunk(chunk_id)`
4. **Structured Answer Schema**:
   - Enforces typed extraction using `GroundedAnswer` with a markdown body and a structured list of `CitationItem` objects.

### 4. Grounding Safety Validation Engine (`app.grounding`)
Every generated response passes through a fail-closed 4-gate validation pipeline before reaching the analyst:
- **Gate 1 (Provenance)**: Confirms that all cited `chunk_id` UUIDs were actually retrieved in the current session.
- **Gate 2 (Entity Consistency)**: Verifies that claimed tickers match the actual passage ticker.
- **Gate 3 (Footnote Synchronization)**: Verifies that every in-text marker (e.g., `[^1]`) has a corresponding citation object and vice-versa.
- **Gate 4 (Lexical Snippet Verification)**: Checks that quoted supporting phrases exist inside the source passage text.

*If any gate detects a violation in strict mode, the answer is flagged with a visible alert.*

### 5. Persistence & Streaming Delivery (`app.chat`)
1. **Database Writes**:
   - Assistant response is stored in `messages`.
   - Verified citations are stored in `message_citations` linked to their respective `chunk_id`s.
2. **Chat stream protocol**

   The API sends UTF-8 `text/plain` with `x-vercel-ai-data-stream: v1`. Each record ends with a newline and contains one prefix followed by JSON. Transport chunks can split a character or contain multiple records.

   - `2:` carries an array of events. Status updates report work in progress. After validation and persistence, `user_message` and `model_resolved` identify the saved prompt and answer. A complete status alone does not signal success.
   - `0:` carries a text string. These are pieces of the already validated answer. Citations and follow-up events reference the saved answer ID. A thread title can also arrive here as a metadata event.
   - `d:{"finishReason":"stop"}` ends a successful response. The server may include usage placeholders. The [browser parser](../../../frontend/src/lib/chatProtocol.ts) requires both IDs, nonblank text, one stop and clean EOF.
   - On server failure `3:` carries a safe JSON error string followed by a single `d:` with reason `error`. The client stops on the error. Invalid or interrupted responses trigger a history reload before offering a retry with the same request ID. Switching threads cancels pending reads.

---

## File Structure

| File | Purpose |
| :--- | :--- |
| **[`agent.py`](agent.py)** | PydanticAI agent definition, dynamic prompt injection, and tool functions (`search_filings`, `read_chunk`). |
| **[`instructions.md`](instructions.md)** | Core compliance prompt enforcing strict grounding, refusal directives, and citation guidelines. |
| **[`instructions.py`](instructions.py)** | Cached system instructions loader with LRU caching. |
| **[`model.py`](model.py)** | Gemini model factory and legacy selection aliases. |
| **[`schemas.py`](schemas.py)** | Pydantic output schemas (`GroundedAnswer`, `CitationItem`). |

---

## Cost & Privacy Architecture

- **Embedding & Chunking**: 100% local (`BAAI/bge-base-en-v1.5` on MPS/CPU) — **$0.00**.
- **Vector & Keyword Storage**: Self-hosted Supabase PostgreSQL (`pgvector` + `tsvector`) — **$0.00**.
- **Agent Reasoning**: Google AI Studio free tier Gemini Flash preview — **$0.00**.
- **Net Operational Cost**: **$0.00 / month** for development and local testing.
