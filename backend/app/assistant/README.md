# Answer generation and delivery

The [orchestrator](../chat/orchestrator.py) routes each turn before generation. A filing question can inherit an issuer from recent conversation. A general finance explanation can proceed without retrieval. Policy responses can bypass generation.

## Evidence available to the agent

[DocumentAgentDeps](agent.py) tracks the initial results, additional passages, conversation context and correction instructions for one turn. Only direct and inherited filing routes enable research. The agent receives each selected chunk's text and identity. Viewer context remains separate.

- `search_filings` invokes the [retriever](../retrieval/README.md) and registers additional results. At most two follow-up searches are available, subject to the remaining request and tool budgets.
  Each search adds up to 12,000 characters of whole records, skipping IDs already in context. The tool is withheld when reported usage plus an average prompt, 4,000 estimated search tokens and a 16,384-token output allowance would exceed the turn budget. This estimate cannot guarantee the final token count.
- The model returns an [AnswerDraft](schemas.py) with ordered claims and integer citation IDs. The backend builds a GroundedAnswer with inline markers and matching citation labels. An output check can request corrections before the [final publication check](../grounding/README.md).

## Limits and retries

The [Gemini factory](model.py) resolves a configured model alias. Both answer attempts share a 75-second deadline, eight request slots and six tool calls. One agent attempt may make several requests. The orchestrator charges a slot for HTTP errors and timeouts because the SDK counts returned responses. A failed final request cannot start a retry.

A first HTTP 429 can retry the same model once when the provider specifies a wait of zero to five seconds. HTTP 404, 500, 502, 503, 504 and transport timeouts can trigger one replacement model using the last configured key. A stalled primary gets 40 seconds when a replacement is available. The replacement gets only the time remaining in the original deadline. Long provider cooldowns stop the turn.

A grounded draft with recognized gaps gets one correction even when already marked partial. A missing source can use one remaining search. On timeout, transport failure, HTTP 429 or 5xx, or usage exhaustion during correction, the saved draft returns through publication validation as partial. Retrieval, follow-up search, attempt and overall agent logs record elapsed time without prompts. Agent totals include reported usage and remaining time.

Each generation requests at most 16,384 output tokens. The answer agent checks a cumulative limit of 100,000 reported input and output tokens across tool calls, corrections and fallback. It checks usage after responses to avoid additional token-count API calls. A response can cross the limit before the agent stops. Failed calls can have unknown token costs. [Offline simulations](../../tests/chat/test_gemini_reliability.py) use synthetic usage metadata.

Initial retrieval runs before the answer timer. Each [query embedding](../../ingest/embedder.py) gets at most two attempts with a five-second transport timeout each. Transient errors normally wait one second. Temporary quota errors require a short explicit delay. Daily exhaustion or an invalid key can switch to a remaining key. Bulk ingestion keeps its separate pacing. Title generation has a separate two-second timeout per candidate and advances only on a 404. These limits do not establish end-to-end latency or daily capacity.

[Coverage checks](coverage.py) run during draft correction, chat publication and client smoke evaluation. The [analysis rules](analysis_coverage.py) check for the requested measure by category and period, Data Center context for NVIDIA disclosures, changes in Microsoft cloud language, supplier-specific urgency, investment scale and timing, and geographic revenue comparisons. Questions about proof of generative AI margin gains require relevant evidence and an explicit limit on causal inference. A safe uncited abstention can still be displayed but cannot pass the client evidence check.

For comparisons naming multiple covered issuers, the agent checks cited issuer coverage. Capital expenditure and purchase commitment questions also require matching terminology in the claim and cited excerpt for each issuer. This heuristic can miss paraphrases or table labels. A missing item can trigger the existing single correction. The chat publication step labels remaining gaps as partial in the answer text so they survive reload. For questions about changes in urgency over time, each named issuer needs an explicit assessment of warning language with inline citations from two distinct filing years on that statement. This checks structure. A reviewer still needs to judge whether the excerpts support the interpretation. Citation validation runs independently. The existing retry can identify a mismatched issuer, filing year, chunk or excerpt by marker without repeating untrusted text in the feedback.

## Persistence and streaming

The server saves the publishable answer and citation references before delivering answer text. The [stream hook](../../../frontend/src/lib/useChatStream.ts) reads a POST response using the following protocol.

The API sends UTF-8 `text/plain` with `x-vercel-ai-data-stream: v1`. Each record ends with a newline and contains one prefix followed by JSON. Transport chunks can split a character or contain multiple records.

- `2:` carries an array of events. Status updates report work in progress. After validation and persistence, `user_message` and `model_resolved` identify the saved prompt and answer. A complete status alone does not signal success.
- `0:` carries a text string. These are pieces of the already validated answer. Citations and follow-up events reference the saved answer ID. A thread title can arrive as a separate metadata event under `2:`.
- `d:{"finishReason":"stop"}` ends a successful response. The server may include usage placeholders. The [browser parser](../../../frontend/src/lib/chatProtocol.ts) requires both IDs, nonblank text, one stop and clean EOF.
- On server failure `3:` carries a safe JSON error string followed by a single `d:` with reason `error`. The client stops on the error. Invalid or interrupted responses trigger a history reload before offering a retry with the same request ID. Switching threads cancels pending reads.

## File Structure

| File | Purpose |
| :--- | :--- |
| **[`agent.py`](agent.py)** | PydanticAI agent definition, dynamic prompt injection, and the `search_filings` tool. |
| **[`instructions.md`](instructions.md)** | Core compliance prompt enforcing strict grounding, refusal directives, and citation guidelines. |
| **[`instructions.py`](instructions.py)** | Cached system instructions loader with LRU caching. |
| **[`model.py`](model.py)** | Gemini model factory and legacy selection aliases. |
| **[`schemas.py`](schemas.py)** | Pydantic output schemas (`AnswerDraft`, `Claim`, `DraftCitation`, `GroundedAnswer`, `CitationItem`). |

---

## Provider use and privacy

Chunking runs locally. The application sends text to Google for embeddings and uses Gemini for answer generation. Prompts, retrieved excerpts and conversation context can reach the provider. Supabase stores filing data and conversations. Review service terms and quotas before processing sensitive material or estimating operating costs.
