# Answer generation and delivery

The [orchestrator](../chat/orchestrator.py) routes each turn before generation. A filing question can inherit an issuer from recent conversation. A general finance explanation can proceed without retrieval. Policy responses can bypass generation.

## Evidence available to the agent

[DocumentAgentDeps](agent.py) tracks the initial results, additional passages, conversation context and correction instructions for one turn. Only direct and inherited filing routes enable research. The agent receives each selected chunk's text and identity. Viewer context remains separate.

- `search_filings` invokes the [retriever](../retrieval/README.md) and registers additional results. At most two follow-up searches are available, subject to the remaining request and tool budgets.
- `read_chunk` accepts an ID from the passages already registered for this turn.
- The model returns an [AnswerDraft](schemas.py) with ordered claims and integer citation IDs. The backend builds a GroundedAnswer with inline markers and matching citation labels. An output check can request corrections before the [final publication check](../grounding/README.md).

## Limits and retries

The [Gemini factory](model.py) resolves a configured model alias. The orchestrator shares usage across at most two agent attempts under a 75-second model deadline. PydanticAI limits usage to eight counted requests and six tool calls. A failed HTTP exchange can leave the request counter unchanged. An attempt can involve multiple requests. Embeddings and title generation have separate paths. These bounds do not predict end-to-end latency or daily capacity.

A first HTTP 429 can retry the same model when the provider specifies a wait of zero to five seconds. For 404, 500, 502, 503 or 504 the orchestrator can try another configured model with the last configured key if the delay and remaining budget allow. When a replacement is configured, a stalled first attempt gets 50 seconds. The replacement uses only the time left within the original deadline. A transport read timeout can end the turn immediately. The 50-second fallback applies when the orchestrator’s own primary timer expires.

[Offline simulations](../../tests/chat/test_gemini_reliability.py) exercise the Gemini SDK with a mock HTTP transport. A correction followed by a 503 and a successful fallback sent three requests. The SDK counted two responses and summed their reported input and output tokens. Missing provider usage is unknown. The answer path sets no explicit per-turn token ceiling.

Initial retrieval runs before the model timer. A query uses the [embedding batch retry loop](../../ingest/embedder.py), which can make eight attempts and sleep for 175 seconds in total before accounting for network time. Title generation has a separate two-second timeout per candidate and advances only on a 404.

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
| **[`agent.py`](agent.py)** | PydanticAI agent definition, dynamic prompt injection, and tool functions (`search_filings`, `read_chunk`). |
| **[`instructions.md`](instructions.md)** | Core compliance prompt enforcing strict grounding, refusal directives, and citation guidelines. |
| **[`instructions.py`](instructions.py)** | Cached system instructions loader with LRU caching. |
| **[`model.py`](model.py)** | Gemini model factory and legacy selection aliases. |
| **[`schemas.py`](schemas.py)** | Pydantic output schemas (`AnswerDraft`, `Claim`, `DraftCitation`, `GroundedAnswer`, `CitationItem`). |

---

## Provider use and privacy

Chunking runs locally. The application sends text to Google for embeddings and uses Gemini for answer generation. Prompts, retrieved excerpts and conversation context can reach the provider. Supabase stores filing data and conversations. Review service terms and quotas before processing sensitive material or estimating operating costs.
