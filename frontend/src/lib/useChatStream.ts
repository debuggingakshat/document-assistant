import { readChatStream, createSubmission } from "@/lib/chatProtocol"
import { selectedModelId } from "@/lib/models"
import { useCallback, useEffect, useRef, useState } from "react"
import { useLocation, useNavigate } from "react-router-dom"
import {
  createThread,
  listMessages,
  type Message,
  type PipelineStatus,
} from "@/lib/api"
import { env } from "@/lib/env"
import { getAccessToken } from "@/lib/supabase"

interface UseChatStreamOptions {
  threadId: string | undefined
}

type Submission = ReturnType<typeof createSubmission>

export function useChatStream({ threadId }: UseChatStreamOptions) {
  const navigate = useNavigate()
  const { key: draftKey } = useLocation()
  const historyGeneration = useRef(0)
  const activeRequest = useRef<AbortController | null>(null)

  useEffect(() => () => activeRequest.current?.abort(), [])

  const [messages, setMessages] = useState<Message[]>([])
  const [isLoading, setIsLoading] = useState(Boolean(threadId))
  const [historyLoaded, setHistoryLoaded] = useState(false)
  const [historyFailed, setHistoryFailed] = useState(false)
  const [isStreaming, setIsStreaming] = useState(false)
  const [pipelineStatus, setPipelineStatus] = useState<PipelineStatus | null>(null)
  const [failed, setFailed] = useState<Submission | null>(null)
  const [error, setError] = useState<string | null>(null)

  const createdThread = useRef<string | undefined>(undefined)

  useEffect(() => {
    if (!threadId || createdThread.current === threadId) return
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
              ? msg.ai_sdk_metadata.suggested_followups.filter(value => typeof value === "string")
              : []),
        }))
        setMessages(enrichedHistory)
        setHistoryLoaded(true)
        setIsLoading(false)
        setError(null)
      })
      .catch((err) => {
        if (isMounted && generation === historyGeneration.current) {
          setHistoryFailed(true)
          setMessages([])
          setError(err instanceof Error ? err.message : "Failed to load messages")
          setIsLoading(false)
        }
      })

    return () => {
      isMounted = false
    }
  }, [threadId])

  const sendMessage = useCallback(
    async (
      content: string,
      modelOverride?: string,
      options?: { parentUserMessageId?: string; editMessageId?: string; requestId?: string }
    ) => {
      const trimmed = content.trim()
      if (!trimmed || isLoading || historyFailed || isStreaming || activeRequest.current) return
      const request = new AbortController()
      activeRequest.current = request
      historyGeneration.current++
      setIsLoading(false)

      setError(null)
      setFailed(null)
      // Only the server knows whether this turn needs filing retrieval.
      setPipelineStatus(null)

      const submission = createSubmission(trimmed, modelOverride || selectedModelId(), options)
      const { model, options: { requestId } } = submission
      const parentUserMessageId = options?.parentUserMessageId
      const editMessageId = options?.editMessageId
      const userMessageId = parentUserMessageId || editMessageId || `user-${Date.now()}`
      const assistantMessageId = `assistant-${Date.now()}`

      let targetThreadId = threadId ?? createdThread.current
      const placeholderThreadId = targetThreadId || `draft-${Date.now()}`

      // Show the draft while the server prepares the response.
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
              m.role === "assistant" && earlier.has(m.ai_sdk_metadata?.parent_user_message_id ?? "")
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
          createdThread.current = newThread.id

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
            void navigate(`/chat/${newThread.id}`, { replace: true, state: { draftKey } })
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

        let accumulatedAssistantText = ""
        let currentAssistantId = assistantMessageId

        for await (const item of readChatStream(response.body, request.signal)) {
          if (request.signal.aborted) return
          if (typeof item === "string") {
            accumulatedAssistantText += item
            const content = accumulatedAssistantText
            setMessages((prev) => prev.map((m) =>
              m.id === assistantMessageId || m.id === currentAssistantId ? { ...m, content } : m
            ))
            continue
          }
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
            const cits = item.citations
            currentAssistantId = item.messageId
            setMessages((prev) =>
              prev.map((m) =>
                (m.id === assistantMessageId || m.id === currentAssistantId)
                  ? {
                      ...m,
                      id: item.messageId,
                      citations: cits,
                    }
                  : m
              )
            )
          } else if (item.type === "model_resolved") {
            currentAssistantId = item.messageId
            setMessages((prev) =>
              prev.map((m) =>
                (m.id === assistantMessageId || m.id === currentAssistantId)
                  ? {
                      ...m,
                      id: item.messageId,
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
            const suggestions = item.suggestions
            currentAssistantId = item.messageId
            setMessages((prev) =>
              prev.map((m) =>
                (m.id === assistantMessageId || m.id === currentAssistantId)
                  ? {
                      ...m,
                      id: item.messageId,
                      suggested_followups: suggestions,
                    }
                  : m
              )
            )
          }
        }
        if (request.signal.aborted) return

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
          setHistoryFailed(true)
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
    [threadId, isStreaming, messages, navigate, draftKey, isLoading, historyFailed]
  )

  return {
    messages,
    isLoading,
    historyFailed,
    historyLoaded,
    isStreaming,
    pipelineStatus,
    error,
    retry: failed ? () => void sendMessage(failed.content, failed.model, failed.options) : null,
    sendMessage,
  }
}
