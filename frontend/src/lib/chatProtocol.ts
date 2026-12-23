import type { Citation, PipelineStatus } from "./api"

type Event =
  | ({ type: "status" } & PipelineStatus)
  | { type: "thread_title"; threadId: string; title: string }
  | { type: "user_message"; messageId: string }
  | { type: "model_resolved"; messageId: string; actualModel: string; requestedModel: string; wasSwitched: boolean; groundingFailed: boolean }
  | { type: "citations"; messageId: string; citations: Citation[] }
  | { type: "suggested_followups"; messageId: string; suggestions: string[] }

function check(condition: unknown): asserts condition {
  if (!condition) throw new Error("The answer stream was incomplete or invalid.")
}

function record(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value)
}

function nonempty(value: unknown): value is string {
  return typeof value === "string" && !!value.trim()
}

function validate(item: unknown): asserts item is Event {
  check(record(item))
  if (item.type === "status") {
    check(nonempty(item.stage) && nonempty(item.message))
    check(item.title === undefined || nonempty(item.title))
    check(item.technical_details === undefined || record(item.technical_details))
    return
  }
  if (item.type === "thread_title") {
    check(nonempty(item.threadId) && nonempty(item.title))
    return
  }
  check(nonempty(item.messageId))
  switch (item.type) {
    case "user_message": return
    case "model_resolved":
      check(nonempty(item.actualModel) && nonempty(item.requestedModel))
      check(typeof item.wasSwitched === "boolean" && typeof item.groundingFailed === "boolean")
      return
    case "suggested_followups":
      check(Array.isArray(item.suggestions) && item.suggestions.every(nonempty))
      return
    case "citations":
      check(Array.isArray(item.citations))
      for (const c of item.citations) {
        check(record(c) && nonempty(c.chunk_id) && nonempty(c.snippet))
        check(typeof c.citation_index === "number" && Number.isSafeInteger(c.citation_index) && c.citation_index > 0)
        for (const key of ["ticker", "company_name", "section", "source_url", "full_context_text", "filing_type", "filing_date"]) {
          check(c[key] == null || typeof c[key] === "string")
        }
      }
      return
    default: check(false)
  }
}

export async function* readChatStream(body: ReadableStream<Uint8Array>, signal: AbortSignal): AsyncGenerator<Event | string> {
  signal.throwIfAborted()
  const reader = body.getReader()
  const cancel = () => { void reader.cancel().catch(() => {}) }
  signal.addEventListener("abort", cancel, { once: true })
  const decoder = new TextDecoder("utf-8", { fatal: true })
  let buffer = ""
  let promptId = ""
  let answerId = ""
  let hasText = false
  let finished = false
  try {
    while (true) {
      const { done, value } = await reader.read()
      signal.throwIfAborted()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const lines = buffer.split("\n")
      buffer = lines.pop()!
      for (const line of lines) {
        signal.throwIfAborted()
        check(!finished && line[1] === ":")
        let payload: unknown
        try {
          payload = JSON.parse(line.slice(2))
        } catch {
          throw new Error("Invalid data in the answer stream.")
        }
        switch (line[0]) {
          case "3":
            throw new Error(nonempty(payload) ? payload : "Unable to complete the answer.")
          case "0":
            check(answerId && typeof payload === "string")
            hasText ||= !!payload.trim()
            yield payload
            break
          case "2":
            check(Array.isArray(payload) && payload.length)
            for (const item of payload) {
              validate(item)
              if (item.type === "user_message") {
                check(!promptId)
                promptId = item.messageId
              } else if (item.type === "model_resolved") {
                check(promptId && !answerId && item.messageId !== promptId)
                answerId = item.messageId
              } else if ("messageId" in item) {
                check(item.messageId === answerId)
              }
              yield item
            }
            break
          case "d":
            check(record(payload) && payload.finishReason === "stop" && hasText)
            finished = true
            break
          default: check(false)
        }
      }
    }
    check(finished && !buffer && !decoder.decode())
  } finally {
    signal.removeEventListener("abort", cancel)
    cancel()
    reader.releaseLock()
  }
}

// A retry of the same write must retain its original request ID and edit target.
export function createSubmission(
  content: string,
  model: string,
  options?: { parentUserMessageId?: string; editMessageId?: string; requestId?: string }
) {
  return { content, model, options: { ...options, requestId: options?.requestId ?? crypto.randomUUID() } }
}
