import { AnswerContent } from "./AnswerContent"
import { modelLabel } from "@/lib/models"
import { promptError } from "@/lib/prompt"
import { memo, useEffect, useMemo, useRef, useState } from "react"
import {
  AlertTriangle,
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  CornerDownRight,
  ExternalLink,
  FileSpreadsheet,
  Pencil,
  RotateCw,
  Share,
  ShieldCheck,
  User,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { ShareThreadModal } from "@/components/chat/ShareThreadModal"
import { citationQuote, indexCitations } from "@/lib/citations"
import { type Citation, type Message, type SharedMessage, type PipelineStatus } from "@/lib/api"
import { formatFullDateTime, formatMessageTime } from "@/lib/dateUtils"
import { cn } from "@/lib/utils"

interface MessageItemProps {
  message: SharedMessage & Partial<Message>
  isStreaming?: boolean
  isStreamingLast?: boolean
  isLatestAssistantTurn?: boolean
  versions?: Message[]
  currentVersionIndex?: number
  onSelectVersion?: (index: number) => void
  onRegenerate?: () => void
  onRetryPrompt?: () => void
  onEditPrompt?: (messageId: string, newContent: string) => void
  pipelineStatus?: PipelineStatus | null
  onSelectCitation?: (citation: Citation) => void
  threadId?: string
  readOnly?: boolean
}

export const MessageItem = memo(function MessageItem({
  message,
  isStreaming,
  isStreamingLast,
  isLatestAssistantTurn,
  versions,
  currentVersionIndex = 0,
  onSelectVersion,
  onRegenerate,
  onRetryPrompt,
  onEditPrompt,
  pipelineStatus,
  onSelectCitation,
  threadId,
  readOnly = false,
}: MessageItemProps) {
  const isUser = message.role === "user"
  const [copied, setCopied] = useState(false)
  const [loadedPrompt, setLoadedPrompt] = useState<string | null>(null)
  const [isEditing, setIsEditing] = useState(false)
  const [editText, setEditText] = useState(message.content)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    if (isEditing && textareaRef.current) {
      textareaRef.current.focus()
      textareaRef.current.style.height = "auto"
      textareaRef.current.style.height = `${Math.min(300, textareaRef.current.scrollHeight)}px`
    }
  }, [isEditing])

  const handleCancelEdit = () => {
    setIsEditing(false)
    setEditText(message.content)
  }

  const editError = isEditing ? promptError(editText) : null

  const handleSaveEdit = () => {
    if (editError) return
    const trimmed = editText.trim()
    if (!trimmed || trimmed === message.content.trim() || isStreaming) {
      setIsEditing(false)
      return
    }
    if (!window.confirm(
      "Replace this prompt, all its answer versions, and the rest of the conversation? " +
      "This cannot be undone after the new answer is saved."
    )) return
    setIsEditing(false)
    if (message.id) onEditPrompt?.(message.id, trimmed)
  }

  const modelBadge = modelLabel(message.ai_sdk_metadata?.model)
  const requestedModelBadge = modelLabel(message.ai_sdk_metadata?.requested_model)

  const timeDisplay = formatMessageTime(message.created_at)
  const fullDateTimeDisplay = formatFullDateTime(message.created_at)

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(message.content)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      window.alert("Copy failed. Select the text and copy it manually.")
    }
  }

  const citationMap = useMemo(
    () => indexCitations(message.citations ?? []),
    [message.citations]
  )

  return (
    <div
      className={cn(
        "group relative flex w-full gap-3 py-3 transition-colors",
        isUser ? "justify-end" : "justify-start"
      )}
    >
      {/* Assistant Avatar: Meridian Emblem */}
      {!isUser && (
        <div className="flex size-7 shrink-0 items-center justify-center rounded-lg border border-border/80 bg-card p-1 shadow-2xs">
          <img
            src="/meridian-emblem-light.png"
            alt="Meridian Research"
            className={cn("size-4.5 object-contain dark:hidden", isStreamingLast && "animate-pulse")}
          />
          <img
            src="/meridian-emblem-dark.png"
            alt="Meridian Research"
            className={cn("size-4.5 object-contain hidden dark:block", isStreamingLast && "animate-pulse")}
          />
        </div>
      )}

      <div
        className={cn(
          "relative flex min-w-0 flex-col max-w-[85%]",
          isUser ? "items-end" : "items-start"
        )}
      >
        {/* Header bar with Sender (Assistant only) */}
        {!isUser && (
          <div className="mb-1 flex flex-wrap min-h-7 items-center gap-1.5 text-[11px] text-muted-foreground px-0.5 flex-row">
            <span className="font-medium text-foreground">
              Document Assistant
            </span>

            {!readOnly && (
              <span
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-md border px-1.5 py-0.5 font-mono text-[9.5px] shadow-2xs transition-colors",
                  message.ai_sdk_metadata?.was_switched
                    ? "border-amber-500/40 bg-amber-500/10 text-amber-600 dark:text-amber-400"
                    : "border-border/60 bg-muted/70 text-muted-foreground"
                )}
                title={
                  message.ai_sdk_metadata?.was_switched
                    ? `Auto-routed to ${modelBadge} (Requested: ${requestedModelBadge || "primary"})`
                    : undefined
                }
              >
                {message.ai_sdk_metadata?.model?.startsWith("gemini-") && (
                  <img
                    src="/gemini-logo.png"
                    alt="Gemini"
                    className="size-3 object-contain shrink-0"
                  />
                )}
                <span>{modelBadge}</span>
                {message.ai_sdk_metadata?.was_switched && (
                  <span className="text-[8.5px] font-semibold text-amber-600/90 dark:text-amber-400/90">
                    (Auto-Routed)
                  </span>
                )}
              </span>
            )}
          </div>
        )}

        {/* Message Box (Subtle card for assistant, refined soft neutral bubble for user) */}
        <div
          className={cn(
            "relative w-full rounded-2xl px-4 py-3 text-[13.5px] leading-relaxed tracking-normal shadow-xs",
            isUser
              ? "border border-border/80 bg-muted/70 text-foreground shadow-2xs"
              : "border border-border/70 bg-card text-foreground"
          )}
        >
          {!isUser && isStreamingLast && !message.content ? (
            <p role="status" className="py-1 text-xs text-muted-foreground">
              {pipelineStatus?.message || "Preparing response…"}
            </p>
          ) : (
            <div className={cn("break-words font-normal", isUser ? "whitespace-pre-wrap text-foreground" : "space-y-1 text-[13.5px]")}>
              {isUser ? (
                isEditing ? (
                  <div className="flex flex-col gap-2 w-full min-w-0 sm:min-w-[min(420px,45vw)]">
                    <textarea
                      ref={textareaRef}
                      aria-label="Edit question"
                      value={editText}
                      onChange={(e) => {
                        setEditText(e.target.value)
                        e.target.style.height = "auto"
                        e.target.style.height = `${Math.min(300, e.target.scrollHeight)}px`
                      }}
                      onKeyDown={(e) => {
                        if (!e.nativeEvent.isComposing && e.key === "Enter" && !e.shiftKey) {
                          e.preventDefault()
                          handleSaveEdit()
                        } else if (e.key === "Escape") {
                          handleCancelEdit()
                        }
                      }}
                      rows={Math.min(8, Math.max(2, editText.split("\n").length))}
                      className="w-full resize-none rounded-xl border border-primary/40 bg-background/90 p-2.5 text-[13.5px] leading-relaxed text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-primary/40 font-sans shadow-inner"
                      placeholder="Edit your question..."
                    />
                    {editError && <p role="alert" className="text-sm text-destructive">{editError}</p>}
                    <div className="flex items-center justify-between gap-2 pt-0.5">
                      <span className="text-[10.5px] text-muted-foreground/80 font-mono">
                        Enter to save · Esc to cancel
                      </span>
                      <div className="flex items-center gap-1.5">
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={handleCancelEdit}
                          className="h-7 px-2.5 text-xs text-muted-foreground hover:text-foreground cursor-pointer"
                        >
                          Cancel
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          onClick={handleSaveEdit}
                          disabled={!!editError || !editText.trim() || editText.trim() === message.content.trim() || isStreaming}
                          className="h-7 gap-1 px-3 text-xs font-medium cursor-pointer shadow-xs"
                        >
                          <span>Save & Submit</span>
                        </Button>
                      </div>
                    </div>
                  </div>
                ) : (
                  message.content
                )
              ) : !message.content ? (
                <div className="flex flex-col gap-2 rounded-lg border border-border/70 bg-muted/30 p-3 text-xs text-muted-foreground my-1 select-none">
                  <div className="flex items-center gap-1.5 font-medium text-foreground">
                    <AlertTriangle className="size-3.5 text-amber-500" />
                    <span>Response interrupted or connection ended</span>
                  </div>
                  <p className="text-[11.5px] leading-relaxed">
                    The stream completed before text was fully received. This can occur during upstream provider failover or network resets.
                  </p>
                  {onRegenerate && (
                    <button
                      type="button"
                      onClick={onRegenerate}
                      className="inline-flex items-center gap-1.5 w-fit rounded-md bg-primary px-2.5 py-1 text-[11px] font-medium text-primary-foreground hover:bg-primary/90 transition-colors cursor-pointer mt-0.5"
                    >
                      <RotateCw className="size-3" />
                      <span>Regenerate Response</span>
                    </button>
                  )}
                </div>
              ) : message.ai_sdk_metadata?.grounding_failed ? (
                <div role="status" className="rounded-lg border border-border bg-muted/30 p-3">
                  <p className="mb-1 flex items-center gap-2 text-sm font-medium">
                    <AlertTriangle className="size-4 text-amber-500" />
                    Answer withheld
                  </p>
                  <p className="text-sm text-muted-foreground">{message.content}</p>
                </div>
              ) : (
                <AnswerContent
                  text={message.content}
                  citationMap={citationMap}
                  isStreamingLast={isStreamingLast}
                  onSelectCitation={onSelectCitation}
                />
              )}
              {!isUser && isStreamingLast && (
                <span className="inline-block h-2.5 w-1 rounded-full animate-pulse bg-foreground align-middle ml-1" />
              )}
            </div>
          )}

          {/* Source buttons */}
          {!isUser && citationMap.size > 0 && (
            <div className="mt-3.5 pt-3 border-t border-border/50">
              <div className="flex items-center gap-1.5 text-[10.5px] font-semibold text-muted-foreground uppercase tracking-wider mb-2 font-mono">
                <ShieldCheck className="size-3.5 text-primary" />
                <span>Sources ({citationMap.size})</span>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {Array.from(citationMap.values()).map((c) => (
                  <button
                    key={c.citation_index}
                    type="button"
                    aria-label={`View source ${c.citation_index}, ${c.ticker || c.company_name || "filing"}`}
                    aria-haspopup="dialog"
                    onClick={(event) => {
                      event.currentTarget.focus({ preventScroll: true })
                      onSelectCitation?.(c)
                    }}
                    className="flex items-center gap-1.5 rounded-lg border border-border/70 bg-muted/40 px-2.5 py-1 text-left text-[11px] text-muted-foreground transition-all hover:border-primary/40 hover:bg-muted hover:text-foreground cursor-pointer shadow-2xs"
                    title={citationQuote(c)}
                  >
                    <span className="font-mono text-[10px] font-bold text-primary">
                      [^{c.citation_index}]
                    </span>
                    <span className="font-medium text-foreground">
                      {c.ticker || c.company_name || "Source"}
                    </span>
                    <span className="text-muted-foreground/80">
                      {c.fiscal_year ? `FY${c.fiscal_year}` : c.filing_type}
                    </span>
                    {c.incomplete_excerpt && <span>Check excerpt</span>}
                    {c.is_table && (
                      <FileSpreadsheet className="size-3 text-amber-500" />
                    )}
                    <ExternalLink className="size-2.5 opacity-60 ml-0.5" />
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Assistant Message Actions & Footer Timestamp (Below the answer box) */}
        {!isUser && message.content && (
          <div className="mt-1.5 flex items-center gap-1 text-[11px] text-muted-foreground select-none">
            {/* Version Branching Navigation */}
            {versions && versions.length > 1 && (
              <div className="flex items-center gap-0.5 font-mono text-[10.5px] text-muted-foreground mr-1.5">
                <button
                  type="button"
                  onClick={() => onSelectVersion?.(currentVersionIndex - 1)}
                  disabled={currentVersionIndex <= 0 || isStreaming}
                  className="flex size-5 items-center justify-center rounded hover:bg-muted text-muted-foreground hover:text-foreground disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer transition-colors"
                  title="Previous version"
                >
                  <ChevronLeft className="size-3" />
                </button>
                <span className="px-1 text-[10px] tabular-nums text-muted-foreground/80 font-medium">
                  {currentVersionIndex + 1} / {versions.length}
                </span>
                <button
                  type="button"
                  onClick={() => onSelectVersion?.(currentVersionIndex + 1)}
                  disabled={currentVersionIndex >= versions.length - 1 || isStreaming}
                  className="flex size-5 items-center justify-center rounded hover:bg-muted text-muted-foreground hover:text-foreground disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer transition-colors"
                  title="Next version"
                >
                  <ChevronRight className="size-3" />
                </button>
              </div>
            )}

            {/* Copy Button (Icon only) */}
            <button
              type="button"
              onClick={() => void handleCopy()}
              className="flex size-6 items-center justify-center rounded-md text-muted-foreground hover:bg-muted/70 hover:text-foreground cursor-pointer transition-colors"
              title={copied ? "Copied!" : "Copy message"}
            >
              {copied ? (
                <Check className="size-3.5 text-emerald-500" />
              ) : (
                <Copy className="size-3.5" />
              )}
            </button>

            {/* Share Response Button (Modal Trigger) */}
            {!readOnly && message.id && (message.thread_id || threadId) && (
              <ShareThreadModal
                key={message.id}
                threadId={message.thread_id || threadId!}
                payload={{ share_type: "single_turn", message_id: message.id }}
                threadTitle={message.content.slice(0, 100)}
                trigger={
                  <button
                    type="button"
                    disabled={isStreaming}
                    className="flex size-6 items-center justify-center rounded-md text-muted-foreground hover:bg-muted/70 hover:text-foreground disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer transition-colors"
                    title="Share response"
                  >
                    <Share className="size-3.5" />
                  </button>
                }
              />
            )}

            {/* Regenerate Button (Icon only) */}
            {!readOnly && onRegenerate && (
              <button
                type="button"
                onClick={onRegenerate}
                disabled={isStreaming}
                className="flex size-6 items-center justify-center rounded-md text-muted-foreground hover:bg-muted/70 hover:text-foreground disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer transition-colors"
                title="Regenerate response"
              >
                <RotateCw
                  className={cn("size-3.5", isStreamingLast && "animate-spin")}
                />
              </button>
            )}

            {/* Timestamp */}
            {timeDisplay && (
              <span
                className="ml-1 font-mono text-[9.5px] text-muted-foreground/60 cursor-default"
                title={fullDateTimeDisplay}
              >
                · {timeDisplay}
              </span>
            )}
          </div>
        )}

        {/* Suggested Follow-Up Questions (Rendered below action bar, Claude-style) */}
        {!isUser &&
          isLatestAssistantTurn &&
          !isStreamingLast &&
          message.suggested_followups &&
          message.suggested_followups.length > 0 && (
            <div className="mt-2.5 flex flex-col gap-1 w-full pl-0.5">
              {message.suggested_followups.map((promptText, pIdx) => {
                const isLoaded = loadedPrompt === promptText
                return (
                  <button
                    key={pIdx}
                    type="button"
                    onClick={() => {
                      window.dispatchEvent(
                        new CustomEvent("meridian_populate_input", {
                          detail: { text: promptText },
                        })
                      )
                      setLoadedPrompt(promptText)
                      setTimeout(() => {
                        setLoadedPrompt((curr) => (curr === promptText ? null : curr))
                      }, 2000)
                    }}
                    className={cn(
                      "group flex items-start sm:items-center gap-2 rounded-lg px-2 py-1 text-left text-[13px] leading-relaxed transition-colors cursor-pointer w-fit max-w-full",
                      isLoaded
                        ? "bg-primary/10 text-primary font-medium"
                        : "text-muted-foreground hover:bg-muted/50 hover:text-foreground"
                    )}
                    title="Click to populate query in editor"
                  >
                    {isLoaded ? (
                      <Check className="size-3.5 text-primary shrink-0 mt-0.5 sm:mt-0" />
                    ) : (
                      <CornerDownRight className="size-3.5 text-muted-foreground/60 shrink-0 transition-colors group-hover:text-foreground mt-0.5 sm:mt-0" />
                    )}
                    <span className="line-clamp-2">
                      {promptText}
                    </span>
                  </button>
                )
              })}
            </div>
          )}

        {/* User Message Actions & Footer Timestamp (Below the user prompt bubble) */}
        {isUser && message.content && !isEditing && (
          <div
            className={cn(
              "mt-1.5 flex items-center gap-1 text-[11px] text-muted-foreground select-none px-1 transition-opacity",
              copied ? "opacity-100" : "opacity-0 group-hover:opacity-100 focus-within:opacity-100 max-md:opacity-100"
            )}
          >
            {/* Copy Button (Icon only) */}
            <button
              type="button"
              onClick={() => void handleCopy()}
              className="flex size-6 items-center justify-center rounded-md text-muted-foreground hover:bg-muted/70 hover:text-foreground cursor-pointer transition-colors"
              title={copied ? "Copied!" : "Copy prompt"}
            >
              {copied ? (
                <Check className="size-3.5 text-emerald-500" />
              ) : (
                <Copy className="size-3.5" />
              )}
            </button>

            {/* Edit Button (Icon only) */}
            {!readOnly && onEditPrompt && (
              <button
                type="button"
                onClick={() => {
                  setEditText(message.content)
                  setIsEditing(true)
                }}
                disabled={isStreaming}
                className="flex size-6 items-center justify-center rounded-md text-muted-foreground hover:bg-muted/70 hover:text-foreground disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer transition-colors"
                title="Edit prompt & change conversation course"
              >
                <Pencil className="size-3.5" />
              </button>
            )}

            {/* Regenerate / Resend Button (Icon only) */}
            {onRetryPrompt && (
              <button
                type="button"
                onClick={onRetryPrompt}
                disabled={isStreaming}
                className="flex size-6 items-center justify-center rounded-md text-muted-foreground hover:bg-muted/70 hover:text-foreground disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer transition-colors"
                title="Resend prompt & generate response"
              >
                <RotateCw
                  className={cn("size-3.5", isStreaming && "animate-spin")}
                />
              </button>
            )}

            {/* Timestamp */}
            {timeDisplay && (
              <span
                className="ml-1 font-mono text-[9.5px] text-muted-foreground/60 cursor-default"
                title={fullDateTimeDisplay}
              >
                · {timeDisplay}
              </span>
            )}
          </div>
        )}
      </div>

      {/* User Avatar */}
      {isUser && (
        <div className="flex size-7 shrink-0 items-center justify-center rounded-lg border border-border/80 bg-muted text-muted-foreground shadow-xs mt-1">
          <User className="size-3.5" />
        </div>
      )}
    </div>
  )
})
