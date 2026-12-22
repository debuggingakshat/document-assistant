import { useCallback, useEffect, useRef, useState } from "react"
import { useOutletContext } from "react-router-dom"
import type { ChatLayoutContext } from "@/components/chat/ChatLayout"
import {
  createThread,
  listMessages,
  type Citation,
  type Message,
  type PipelineStatus,
} from "@/lib/api"
import { env } from "@/lib/env"
import { getAccessToken } from "@/lib/supabase"

interface UseChatStreamOptions {
  threadId: string | undefined
}

interface Submission {
  content: string
  model: string
  options: { parentUserMessageId?: string; editMessageId?: string; requestId: string }
}

export function useChatStream({ threadId }: UseChatStreamOptions) {
  const { threadMessagesCache } = useOutletContext<ChatLayoutContext>()
  const historyGeneration = useRef(0)
  const activeRequest = useRef<AbortController | null>(null)

  useEffect(() => () => activeRequest.current?.abort(), [])

  const [messages, setMessages] = useState<Message[]>([])
  const [isLoading, setIsLoading] = useState(false)
  const [isStreaming, setIsStreaming] = useState(false)
  const [pipelineStatus, setPipelineStatus] = useState<PipelineStatus | null>(null)
  const [failed, setFailed] = useState<Submission | null>(null)
  const [error, setError] = useState<string | null>(null)

  // Track the current active thread ID (initialized from route or set when draft creates a thread)
  const [activeThreadId, setActiveThreadId] = useState<string | undefined>(threadId)
  const justCreatedThreadIdRef = useRef<string | null>(null)

  useEffect(() => {
    setActiveThreadId(threadId)
  }, [threadId])

  // Automatically keep in-memory cache fresh for instant switches
  useEffect(() => {
    if (activeThreadId && !isStreaming && messages.length > 0) {
      threadMessagesCache.set(activeThreadId, messages)
    }
  }, [activeThreadId, isStreaming, messages, threadMessagesCache])

  // Universal reset listener: when user clicks "New Research Thread", clear all session state
  useEffect(() => {
    function handleResetToDraft() {
      activeRequest.current?.abort()
      activeRequest.current = null
      setMessages([])
      setFailed(null)
      setActiveThreadId(undefined)
      setIsLoading(false)
      setIsStreaming(false)
      setPipelineStatus(null)
      setError(null)
      justCreatedThreadIdRef.current = null
      if (typeof window !== "undefined") {
        window.history.replaceState(null, "", "/")
      }
    }

    window.addEventListener("meridian_reset_to_draft", handleResetToDraft)
    return () => {
      window.removeEventListener("meridian_reset_to_draft", handleResetToDraft)
    }
  }, [])

  // Load message history when threadId changes
  useEffect(() => {
    if (!threadId) {
      setMessages([])
      setIsLoading(false)
      setError(null)
      return
    }

    // If this thread was just created on the fly in draft mode, do not wipe/refetch
    if (justCreatedThreadIdRef.current === threadId) {
      justCreatedThreadIdRef.current = null
      return
    }

    // The cache belongs to this signed-in layout only.
    const cached = threadMessagesCache.get(threadId)
    if (cached && cached.length > 0) {
      setMessages(cached)
      setIsLoading(false)
    } else {
      setIsLoading(true)
    }

    let isMounted = true
    const generation = historyGeneration.current

    // Citations are now directly embedded in the single backend payload (N+1 cascade eliminated)
    listMessages(threadId)
      .then((history) => {
        if (!isMounted || generation !== historyGeneration.current) return
        const enrichedHistory = history.map((msg) => ({
          ...msg,
          suggested_followups:
            msg.suggested_followups ||
            (Array.isArray(msg.ai_sdk_metadata?.suggested_followups)
              ? (msg.ai_sdk_metadata.suggested_followups as string[])
              : []),
        }))
        threadMessagesCache.set(threadId, enrichedHistory)
        setMessages(enrichedHistory)
        setIsLoading(false)
        setError(null)
      })
      .catch((err) => {
        if (isMounted && generation === historyGeneration.current) {
          threadMessagesCache.delete(threadId)
          setMessages([])
          setError(err instanceof Error ? err.message : "Failed to load messages")
          setIsLoading(false)
        }
      })

    return () => {
      isMounted = false
    }
  }, [threadId, threadMessagesCache])

  const sendMessage = useCallback(
    async (
      content: string,
      modelOverride?: string,
      options?: { parentUserMessageId?: string; editMessageId?: string; requestId?: string }
    ) => {
      const trimmed = content.trim()
      if (!trimmed || isStreaming || activeRequest.current) return
      const request = new AbortController()
      activeRequest.current = request
      historyGeneration.current++
      setIsLoading(false)

      setError(null)
      setFailed(null)
      setPipelineStatus({
        stage: "searching",
        message: "Searching SEC 10-K filings with hybrid keyword & vector retrieval...",
      })

      const requestId = options?.requestId ?? crypto.randomUUID()
      const model = modelOverride || localStorage.getItem("selected_llm_model") || "gemini-2.5-flash"
      const submission = { content: trimmed, model, options: { ...options, requestId } }
      const parentUserMessageId = options?.parentUserMessageId
      const editMessageId = options?.editMessageId
      const userMessageId = parentUserMessageId || editMessageId || `user-${Date.now()}`
      const assistantMessageId = `assistant-${Date.now()}`

      let targetThreadId = activeThreadId || threadId
      const placeholderThreadId = targetThreadId || `draft-${Date.now()}`

      // 1. OPTIMISTIC MOUNT (0ms UI latency): Immediately show user prompt & assistant thinking state
      const initialAssistantMsg: Message = {
        id: assistantMessageId,
        thread_id: placeholderThreadId,
        role: "assistant",
        content: "",
        created_at: new Date().toISOString(),
        citations: [],
        suggested_followups: [],
        ai_sdk_metadata: {
          parent_user_message_id: userMessageId,
          model,
        },
      }

      if (editMessageId) {
        // Edit turn: truncate messages from edit target and mount updated prompt + fresh assistant response
        setMessages((prev) => {
          const editIdx = prev.findIndex((m) => m.id === editMessageId)
          if (editIdx === -1) return prev
          const targetMsg = prev[editIdx]
          const earlier = new Set(prev.slice(0, editIdx).filter((m) => m.role === "user").map((m) => m.id))
          const updated = [
            ...prev.filter((m, index) => index < editIdx || (
              m.role === "assistant" && earlier.has(m.ai_sdk_metadata?.parent_user_message_id)
            )),
            { ...targetMsg, content: trimmed },
            initialAssistantMsg,
          ]
          return updated
        })
      } else if (parentUserMessageId) {
        // Regeneration turn: append new assistant version under the existing user prompt
        setMessages((prev) => [...prev, initialAssistantMsg])
      } else {
        const userMsg: Message = {
          id: userMessageId,
          thread_id: placeholderThreadId,
          role: "user",
          content: trimmed,
          created_at: new Date().toISOString(),
        }
        setMessages((prev) => [...prev, userMsg, initialAssistantMsg])
      }
      setIsStreaming(true)

      // 2. If in draft mode (no thread exists yet), create the thread on the fly in the background!
      // Decoupled architecture: New threads always initialize as "Untitled Analysis"; the backend LLM semantic gate titles the thread.
      if (!targetThreadId) {
        try {
          const newThread = await createThread("Untitled Analysis")
          if (request.signal.aborted) return
          targetThreadId = newThread.id
          setActiveThreadId(newThread.id)
          justCreatedThreadIdRef.current = newThread.id

          // Re-link the optimistically mounted messages to the real thread ID
          setMessages((prev) =>
            prev.map((m) =>
              m.thread_id === placeholderThreadId ? { ...m, thread_id: newThread.id } : m
            )
          )

          if (typeof window !== "undefined") {
            window.dispatchEvent(
              new CustomEvent("meridian_thread_created", { detail: newThread })
            )
            window.history.replaceState(null, "", `/chat/${newThread.id}`)
          }
        } catch (err) {
          if (request.signal.aborted) return
          activeRequest.current = null
          setFailed(submission)
          setError(err instanceof Error ? err.message : "Failed to initialize research thread")
          setMessages((prev) =>
            prev.filter((m) => m.id !== assistantMessageId && m.id !== userMessageId)
          )
          setPipelineStatus(null)
          setIsStreaming(false)
          return
        }
      }

      let fusionAlgorithm: string | undefined
      let committed = false
      let finished = false
      let retryable = true
      try {
        const token = await getAccessToken()
        if (request.signal.aborted) return
        const headers: Record<string, string> = {
          "Content-Type": "application/json",
        }
        if (token) {
          headers.Authorization = `Bearer ${token}`
        }

        const response = await fetch(`${env.apiBaseUrl}/chat/stream`, {
          method: "POST",
          signal: request.signal,
          headers,
          body: JSON.stringify({
            threadId: targetThreadId,
            requestId,
            confirmEdit: Boolean(editMessageId),
            lastMessageId: editMessageId ? messages.at(-1)?.id : undefined,
            messages: [{ role: "user", content: trimmed }],
            model,
            parentUserMessageId,
            editMessageId,
          }),
        })

        if (!response.ok) {
          retryable = response.status >= 500 || response.status === 429
          const errorData = await response.json().catch(() => null)
          const message = errorData?.detail || `Server returned ${response.status}`
          throw new Error(message)
        }

        if (!response.body) {
          throw new Error("No response body received from server")
        }

        const reader = response.body.getReader()
        const decoder = new TextDecoder()
        let buffer = ""
        let accumulatedAssistantText = ""
        let currentAssistantId = assistantMessageId

        while (true) {
          const { done, value } = await reader.read()
          if (request.signal.aborted) return
          if (done) break

          buffer += decoder.decode(value, { stream: true })
          const lines = buffer.split("\n")
          buffer = lines.pop() ?? ""

          for (const line of lines) {
            if (!line) continue

            if (line.startsWith("d:")) {
              finished = JSON.parse(line.slice(2)).finishReason === "stop"
            }

            if (line.startsWith("3:")) {
              const message: unknown = JSON.parse(line.slice(2))
              throw new Error(typeof message === "string" ? message : "Unable to complete the answer")
            }

            // 0: Text chunks
            if (line.startsWith("0:")) {
              try {
                const textChunk = JSON.parse(line.slice(2)) as string
                accumulatedAssistantText += textChunk

                // Update assistant message content in state
                setMessages((prev) =>
                  prev.map((m) =>
                    (m.id === assistantMessageId || m.id === currentAssistantId)
                      ? { ...m, content: accumulatedAssistantText }
                      : m
                  )
                )
              } catch {
                // Ignore parse failures
              }
            }

            // 2: Structured metadata events (status, citations)
            else if (line.startsWith("2:")) {
              try {
                const dataArr = JSON.parse(line.slice(2))
                if (Array.isArray(dataArr)) {
                  for (const item of dataArr) {
                    if (item.type === "user_message" && typeof item.messageId === "string") {
                      committed = true
                      setMessages((prev) => prev.map((m) => {
                        if (m.id === userMessageId) return { ...m, id: item.messageId }
                        if (m.id !== assistantMessageId) return m
                        return {
                          ...m,
                          ai_sdk_metadata: { ...m.ai_sdk_metadata, parent_user_message_id: item.messageId },
                        }
                      }))
                    } else if (item.type === "status") {
                      // Fusion and reasoning can arrive in the same render batch.
                      if (item.stage === "fusion" && typeof item.technical_details?.algorithm === "string") {
                        fusionAlgorithm = item.technical_details.algorithm
                      }
                      setPipelineStatus({
                        stage: item.stage,
                        title: item.title,
                        message: item.message,
                        technical_details: fusionAlgorithm
                          ? { algorithm: fusionAlgorithm, ...item.technical_details }
                          : item.technical_details,
                      })
                      if (item.stage === "complete") {
                        setTimeout(() => setPipelineStatus(null), 800)
                      }
                    } else if (item.type === "thread_title") {
                      if (typeof window !== "undefined") {
                        window.dispatchEvent(
                          new CustomEvent("thread_title_updated", {
                            detail: {
                              threadId: item.threadId,
                              title: item.title,
                            },
                          })
                        )
                      }
                    } else if (item.type === "citations") {
                      const cits = item.citations as Citation[]
                      if (item.messageId) currentAssistantId = item.messageId
                      setMessages((prev) =>
                        prev.map((m) =>
                          (m.id === assistantMessageId || m.id === currentAssistantId)
                            ? {
                                ...m,
                                id: item.messageId || m.id,
                                citations: cits,
                              }
                            : m
                        )
                      )
                    } else if (item.type === "model_resolved") {
                      if (item.messageId) currentAssistantId = item.messageId
                      setMessages((prev) =>
                        prev.map((m) =>
                          (m.id === assistantMessageId || m.id === currentAssistantId)
                            ? {
                                ...m,
                                id: item.messageId || m.id,
                                ai_sdk_metadata: {
                                  ...m.ai_sdk_metadata,
                                  model: item.actualModel,
                                  requested_model: item.requestedModel,
                                  was_switched: item.wasSwitched,
                                  grounding_failed: item.groundingFailed === true,
                                },
                              }
                            : m
                        )
                      )
                    } else if (item.type === "suggested_followups") {
                      const suggestions = (item.suggestions as string[]) || []
                      if (item.messageId) currentAssistantId = item.messageId
                      setMessages((prev) =>
                        prev.map((m) =>
                          (m.id === assistantMessageId || m.id === currentAssistantId)
                            ? {
                                ...m,
                                id: item.messageId || m.id,
                                suggested_followups: suggestions,
                              }
                            : m
                        )
                      )
                    }
                  }
                }
              } catch {
                // Ignore parse failures
              }
            }
          }
        }

        if (!finished || !committed) throw new Error("The answer stream ended early.")

        // Inform application that stream finished to trigger title & thread synchronization
        if (typeof window !== "undefined") {
          window.dispatchEvent(
            new CustomEvent("meridian_stream_finished", {
              detail: { threadId: targetThreadId },
            })
          )
        }
      } catch (err) {
        if (request.signal.aborted) return
        const errMsg = err instanceof Error ? err.message : "Failed to send message"
        // A lost response can follow a successful commit. Recover the saved
        // conversation before offering a retry with the same submission ID.
        setMessages(messages)
        try {
          const history = await listMessages(targetThreadId)
          if (request.signal.aborted) return
          threadMessagesCache.set(targetThreadId, history)
          setMessages(history)
          if (committed || history.at(-1)?.id !== messages.at(-1)?.id) {
            setError("The stream stopped. The latest saved conversation is shown.")
            window.dispatchEvent(new CustomEvent("meridian_stream_finished", {
              detail: { threadId: targetThreadId },
            }))
            return
          }
        } catch {
          if (request.signal.aborted) return
          setError("Could not verify the saved conversation. Reload before continuing.")
          return
        }
        setError(errMsg)
        if (retryable) setFailed(submission)
      } finally {
        if (activeRequest.current === request) {
          activeRequest.current = null
          setIsStreaming(false)
          setPipelineStatus(null)
        }
      }
    },
    [activeThreadId, threadId, isStreaming, messages, threadMessagesCache]
  )

  return {
    messages,
    isLoading,
    isStreaming,
    pipelineStatus,
    error,
    retry: failed ? () => void sendMessage(failed.content, failed.model, failed.options) : null,
    sendMessage,
  }
}
