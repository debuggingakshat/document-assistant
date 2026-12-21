import { promptError } from "@/lib/prompt"
import { memo, useEffect, useMemo, useRef, useState } from "react"
import katex from "katex"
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
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { FinancialTable } from "@/components/chat/FinancialTable"
import { highlightFinancialFigures } from "@/components/chat/SourcePassageSheet"
import {
  HoverCard,
  HoverCardContent,
  HoverCardTrigger,
} from "@/components/ui/hover-card"
import { ShareThreadModal } from "@/components/chat/ShareThreadModal"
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
  hasResponse?: boolean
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
  hasResponse: _hasResponse = true,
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
    setIsEditing(false)
    if (message.id) onEditPrompt?.(message.id, trimmed)
  }

  const modelBadge = useMemo(() => {
    const raw = message.ai_sdk_metadata?.model
    if (raw === "gemini-3-flash" || raw === "gemini-3-flash-preview") return "Gemini 3 Flash"
    if (raw === "gemini-3.5-flash-lite") return "Gemini 3.5 Flash Lite"
    if (raw === "gemini-flash-lite-latest") return "Gemini Flash Lite"
    if (raw === "gemini-2.5-flash") return "Gemini 2.5 Flash"
    if (raw === "gemini-2.0-flash" || raw === "gemini-3.8-flash") return "Gemini 2.0 Flash"
    if (raw === "gemini-2.0-flash-lite") return "Gemini 2.0 Flash Lite"
    if (raw === "gemini-3.1-flash-lite" || raw === "gemini-3.1-flash-lite-preview") return "Gemini 3.1 Flash Lite"
    return raw || "Gemini 3.5 Flash Lite"
  }, [message.ai_sdk_metadata])

  const requestedModelBadge = useMemo(() => {
    const raw = message.ai_sdk_metadata?.requested_model
    if (!raw) return null
    if (raw === "gemini-3-flash" || raw === "gemini-3-flash-preview") return "Gemini 3 Flash"
    if (raw === "gemini-3.5-flash-lite") return "Gemini 3.5 Flash Lite"
    if (raw === "gemini-flash-lite-latest") return "Gemini Flash Lite"
    if (raw === "gemini-2.5-flash") return "Gemini 2.5 Flash"
    if (raw === "gemini-2.0-flash" || raw === "gemini-3.8-flash") return "Gemini 2.0 Flash"
    if (raw === "gemini-2.0-flash-lite") return "Gemini 2.0 Flash Lite"
    if (raw === "gemini-3.1-flash-lite" || raw === "gemini-3.1-flash-lite-preview") return "Gemini 3.1 Flash Lite"
    return raw
  }, [message.ai_sdk_metadata])

  const timeDisplay = formatMessageTime(message.created_at)
  const fullDateTimeDisplay = formatFullDateTime(message.created_at)

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(message.content)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      // Clipboard failed or denied
    }
  }

  // Uniform 1% -> 100% progressive ticker with stage-anchored pacing and asymptotic velocity decay
  const [smoothPercent, setSmoothPercent] = useState<number>(1)
  const [hasFinished100, setHasFinished100] = useState<boolean>(false)
  const animFrameRef = useRef<number | null>(null)
  const lastTickTimeRef = useRef<number>(Date.now())

  const shouldShowProgress = !isUser && isStreamingLast && (!message.content || !hasFinished100)

  useEffect(() => {
    if (!isStreamingLast || isUser) {
      setSmoothPercent(1)
      setHasFinished100(false)
      return
    }

    // Determine target percentage based on real backend pipeline stage
    let target = 28
    const stage = pipelineStatus?.stage

    if (message.content && message.content.length > 0) {
      target = 100
    } else if (stage === "searching") {
      target = 28
    } else if (stage === "fusion") {
      target = 42
    } else if (stage === "reasoning") {
      target = 88
    } else if (stage === "validating") {
      target = 96
    } else if (stage === "complete") {
      target = 100
    }

    let isRunning = true

    function tick() {
      if (!isRunning) return

      const now = Date.now()
      const dt = now - lastTickTimeRef.current

      // Dynamically pace each pipeline stage according to empirical backend latency:
      // Step 1 (Embedding + pgvector retrieval) takes ~2.5s -> 85ms/step
      // Step 3 (PydanticAI LLM reasoning) takes ~5.5s -> progressive 45ms -> 400ms decay
      let requiredInterval = 40
      if (target === 100) {
        requiredInterval = 20 // Rapid sweep when answer is ready
      } else if (stage === "searching") {
        requiredInterval = 85 // Spreads 1% -> 28% across 2.4 seconds smoothly without pausing
      } else if (stage === "fusion") {
        requiredInterval = 40
      } else if (stage === "reasoning") {
        if (smoothPercent < 50) requiredInterval = 45 // Quick ramp to 50%
        else if (smoothPercent < 68) requiredInterval = 85 // Steady ramp to 68%
        else if (smoothPercent < 82) requiredInterval = 175 // Easing ramp to 82%
        else requiredInterval = 400 // Asymptotic creep to 88% while LLM thinks
      }

      if (dt >= requiredInterval) {
        lastTickTimeRef.current = now

        setSmoothPercent((prev) => {
          if (prev >= 100) {
            return 100
          }

          if (target === 100) {
            // Rapid finish sweep to 100% when answer is ready
            return Math.min(100, prev + 4)
          }

          if (prev < target) {
            return prev + 1
          }

          // In Step 1 (Searching), if pgvector takes >2.5s, gently creep up to 32% so it never freezes
          if (stage === "searching" && prev < 32 && Math.random() < 0.25) {
            return prev + 1
          }

          // In Step 3 (LLM reasoning), if backend takes >6s, gently creep (up to 92%) so ticker never looks frozen
          if (stage === "reasoning" && prev < 92 && Math.random() < 0.2) {
            return prev + 1
          }

          return prev
        })
      }

      animFrameRef.current = requestAnimationFrame(tick)
    }

    animFrameRef.current = requestAnimationFrame(tick)

    return () => {
      isRunning = false
      if (animFrameRef.current) {
        cancelAnimationFrame(animFrameRef.current)
      }
    }
  }, [isStreamingLast, isUser, pipelineStatus?.stage, message.content, smoothPercent])

  // Hold at 100% for 250ms celebration before seamlessly revealing answer
  useEffect(() => {
    if (smoothPercent >= 100 && message.content && message.content.length > 0) {
      const timer = setTimeout(() => {
        setHasFinished100(true)
      }, 250)
      return () => clearTimeout(timer)
    }
  }, [smoothPercent, message.content])

  // Compute stage-anchored label and 10-bar fill
  // CRITICAL: Step labels strictly follow backend stage truth, eliminating state drift
  const progressInfo = useMemo(() => {
    const percent = Math.min(100, Math.max(1, Math.round(smoothPercent)))
    const filledBars = Math.min(10, Math.max(1, Math.ceil(percent / 10)))

    const stage = pipelineStatus?.stage
    let label = "Step 1 of 4: Hybrid Retrieval"

    if (stage === "searching") {
      label = "Step 1 of 4: Hybrid Retrieval"
    } else if (stage === "fusion") {
      label = "Step 2 of 4: Rank Fusion"
    } else if (stage === "reasoning") {
      // While in Step 3, ALWAYS display Step 3: Agent Synthesis regardless of %
      label = "Step 3 of 4: Agent Synthesis"
    } else if (stage === "validating") {
      label = "Step 4 of 4: Grounding Verification"
    } else if (stage === "complete" || (message.content && percent >= 100)) {
      label = "Step 4 of 4: Verification Complete"
    } else {
      // Pure fallback if pipelineStatus has not yet arrived
      if (percent < 25) label = "Step 1 of 4: Hybrid Retrieval"
      else if (percent < 40) label = "Step 2 of 4: Rank Fusion"
      else if (percent < 90) label = "Step 3 of 4: Agent Synthesis"
      else label = "Step 4 of 4: Grounding Verification"
    }

    return { percent, label, filledBars }
  }, [smoothPercent, pipelineStatus?.stage, message.content])

  // Map citation_index to Citation object + parse inline source entries from text
  const citationMap = useMemo(() => {
    const map = new Map<number, Citation>()
    if (message.citations) {
      for (const c of message.citations) {
        const numIdx = Number(c.citation_index)
        if (!isNaN(numIdx)) {
          map.set(numIdx, c)
        }
      }
    }

    // Also extract source lines from message text if model hallucinated/listed them:
    // e.g. "- [^5] Amazon.com, Inc. (AMZN) FY2023 10-K, Item 8 - Note 1 (Accounting Policies)"
    const sourceLineRegex = /(?:^|\n)\s*-\s*\[\^(\d+)\]\s*([^,\n]+)(?:,\s*([^\n]+))?/g
    let match: RegExpExecArray | null
    while ((match = sourceLineRegex.exec(message.content)) !== null) {
      const idx = parseInt(match[1], 10)
      if (!map.has(idx)) {
        const fullDetail = match[0].trim()
        const compOrSec = match[2]?.trim() || "SEC Source"
        const rest = match[3]?.trim() || ""

        const tickerMatch = fullDetail.match(/\(([A-Z]{1,5})\)/)
        const fyMatch = fullDetail.match(/FY(\d{4})/i)

        map.set(idx, {
          chunk_id: `extracted-${idx}`,
          citation_index: idx,
          ticker: tickerMatch ? tickerMatch[1] : (message.citations?.[0]?.ticker || "SEC"),
          company_name: compOrSec.replace(/\s*\([A-Z]+\)/, "").trim(),
          filing_type: "10-K",
          fiscal_year: fyMatch ? parseInt(fyMatch[1], 10) : (message.citations?.[0]?.fiscal_year || 2023),
          section: rest || compOrSec,
          snippet: fullDetail.replace(/^-\s*\[\^\d+\]\s*/, ""),
        })
      }
    }

    return map
  }, [message.citations, message.content])

  // Helper to safely render KaTeX math expressions
  function renderMath(math: string, displayMode: boolean): React.ReactNode {
    try {
      const cleanMath = math.trim()
      const html = katex.renderToString(cleanMath, {
        displayMode,
        throwOnError: false,
        trust: false,
        maxSize: 20,
        maxExpand: 1000,
      })
      return (
        <span
          className={cn(
            displayMode
              ? "my-2.5 block overflow-x-auto py-2 px-3 text-center rounded-xl bg-muted/30 border border-border/50 text-[14px]"
              : "inline-block px-1 align-baseline text-[13.5px]"
          )}
          dangerouslySetInnerHTML={{ __html: html }}
        />
      )
    } catch {
      return <code className="font-mono text-xs">{math}</code>
    }
  }

  // Differentiates true mathematical equations (Altman Z, WACC, subscripts, Greek) from financial currency values ($45B, $201M)
  function isLikelyMath(str: string): boolean {
    const trimmed = str.trim()
    // Explicit currency / percentage numbers e.g. "$201,183 million", "$45B", "50%" are NOT math
    if (/^\d[\d,.]*(?:[kKmMbBtT]|(?:\s*(?:million|billion|trillion|percent|%)))?$/i.test(trimmed)) {
      return false
    }
    // LaTeX backslash commands (e.g. \text, \le, \ge, \frac, \times, \alpha, \sum)
    if (/\\[a-zA-Z]+/.test(trimmed)) return true
    // Subscripts or superscripts (e.g. X_1, R^2, Z_3)
    if (/[a-zA-Z]_[0-9a-zA-Z]/.test(trimmed) || /[a-zA-Z]\^[0-9a-zA-Z]/.test(trimmed)) return true
    // Mathematical relationships between variables and operators (e.g. Z > 2.99, x = y + z)
    if (/[a-zA-Z]\s*[=><+\-*/]\s*[0-9a-zA-Z]/.test(trimmed)) return true
    // Standalone variables with subscripts (e.g. X_1, X_5)
    if (/^[a-zA-Z]_[0-9a-zA-Z]+$/.test(trimmed)) return true
    return false
  }

  // Render inline formatting (citations, bold, italics, code, math, superscripts)
  function renderInlineSpans(inlineText: string): React.ReactNode {
    const ESC_AST = "\uE000"
    const ESC_UND = "\uE001"
    const sanitized = inlineText.replace(/\\\*/g, ESC_AST).replace(/\\_/g, ESC_UND)

    const inlineRegex = /(\[\^\d+\]|\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`|\\\(.+?\\\)|\$(?!\d|\s)[^$\n]*?(?<!\s)\$)/g
    const parts = sanitized.split(inlineRegex)

    const unescape = (str: string) => str.replaceAll(ESC_AST, "*").replaceAll(ESC_UND, "_")

    return parts.map((part, i) => {
      if (!part) return null

      // Inline LaTeX Math \( ... \)
      if (part.startsWith("\\(") && part.endsWith("\\)") && part.length >= 4) {
        return <span key={i}>{renderMath(unescape(part.slice(2, -2)), false)}</span>
      }

      // Inline Math $ ... $
      if (part.startsWith("$") && part.endsWith("$") && part.length >= 3) {
        const inner = part.slice(1, -1)
        if (isLikelyMath(inner)) {
          return <span key={i}>{renderMath(unescape(inner), false)}</span>
        }
        return (
          <span key={i}>
            ${renderInlineSpans(unescape(inner))}$
          </span>
        )
      }

      // Interactive Citation Chip [^n]
      const citMatch = part.match(/^\[\^(\d+)\]$/)
      if (citMatch) {
        const index = parseInt(citMatch[1], 10)
        const cit: Citation =
          citationMap.get(index) ||
          message.citations?.find((c) => c.citation_index === index) ||
          (message.citations && message.citations.length >= index
            ? message.citations[index - 1]
            : undefined) ||
          (message.citations && message.citations.length > 0
            ? message.citations[message.citations.length - 1]
            : undefined) || {
            chunk_id: `cit-${index}`,
            citation_index: index,
            ticker: message.citations?.[0]?.ticker || "SEC",
            company_name: "SEC Ingested Filing",
            filing_type: "10-K",
            fiscal_year: 2023,
            section: "Financial Statements & Notes",
            snippet: `Referenced SEC 10-K filing passage citation [^${index}].`,
          }

        return (
          <HoverCard key={i} openDelay={150} closeDelay={100}>
            <HoverCardTrigger asChild>
              <button
                type="button"
                onClick={() => onSelectCitation?.(cit)}
                className="inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 mx-0.5 font-mono text-[11px] font-semibold bg-primary/10 text-primary hover:bg-primary/20 hover:ring-1 hover:ring-primary/40 align-baseline cursor-pointer transition-all"
              >
                <span>[^{index}]</span>
              </button>
            </HoverCardTrigger>
            <HoverCardContent className="w-88 space-y-2 text-left shadow-lg border border-border/80">
              <div className="flex items-center justify-between border-b border-border/60 pb-1.5">
                <div className="flex items-center gap-1.5 truncate">
                  <span className="flex size-5 shrink-0 items-center justify-center rounded bg-primary/10 font-mono text-[10px] font-bold text-primary border border-primary/25">
                    [^{index}]
                  </span>
                  <span className="font-semibold text-foreground truncate text-xs">
                    {cit.company_name || cit.ticker || "SEC 10-K Reference"}
                  </span>
                </div>
                <Badge variant="ticker">{cit.ticker || "10-K"}</Badge>
              </div>

              <p className="font-mono text-[10px] text-muted-foreground truncate">
                {cit.filing_type || "10-K"} · FY{cit.fiscal_year || "Latest"} · {cit.section || "Disclosures"}
              </p>

              {/* Cited Evidence with Highlighted Financial Figures */}
              <div className="rounded-md border border-primary/25 bg-primary/5 p-2.5 text-[11px] text-foreground/90 leading-relaxed max-h-28 overflow-y-auto">
                <span className="text-[9.5px] font-mono font-bold text-primary block mb-1 uppercase tracking-wider">
                  Cited Supporting Evidence:
                </span>
                <p className="line-clamp-3 italic">
                  {highlightFinancialFigures(cit.snippet || cit.full_context_text || "Referenced SEC disclosure context.")}
                </p>
              </div>

              <div className="pt-0.5 flex items-center justify-between text-[10px] text-primary font-medium">
                <span>Click to inspect full passage & metrics</span>
                <ExternalLink className="size-2.5" />
              </div>
            </HoverCardContent>
          </HoverCard>
        )
      }

      // Bold text **bold**
      if (part.startsWith("**") && part.endsWith("**") && part.length >= 4) {
        return (
          <strong key={i} className="font-semibold text-foreground">
            {unescape(part.slice(2, -2))}
          </strong>
        )
      }

      // Italic text *italic*
      if (part.startsWith("*") && part.endsWith("*") && part.length >= 2) {
        return (
          <em key={i} className="italic text-foreground/90">
            {unescape(part.slice(1, -1))}
          </em>
        )
      }

      // Inline code `code`
      if (part.startsWith("`") && part.endsWith("`") && part.length >= 2) {
        return (
          <code
            key={i}
            className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] text-foreground border border-border/60"
          >
            {unescape(part.slice(1, -1))}
          </code>
        )
      }

      return <span key={i}>{unescape(part)}</span>
    })
  }

  // Render text blocks containing paragraphs, headings, lists, and formatted callouts
  function renderTextBlock(textBlock: string, blockKey: string | number) {
    const lines = textBlock.split("\n")
    const elements: React.ReactNode[] = []
    let listBuffer: string[] = []
    let calloutBuffer: string[] = []

    function flushList() {
      if (listBuffer.length > 0) {
        const currentItems = [...listBuffer]
        elements.push(
          <ul
            key={`ul-${elements.length}`}
            className="my-2 space-y-1 pl-5 list-disc text-[13px] text-foreground/90"
          >
            {currentItems.map((item, idx) => (
              <li key={idx} className="leading-relaxed">
                {renderInlineSpans(item)}
              </li>
            ))}
          </ul>
        )
        listBuffer = []
      }
    }

    function flushCallout() {
      if (calloutBuffer.length > 0) {
        const fullBlockText = calloutBuffer.join(" ")
        const isWarning =
          fullBlockText.includes("[!WARNING]") ||
          fullBlockText.includes("High Demand Notice") ||
          fullBlockText.includes("Alert") ||
          fullBlockText.includes("Warning")

        // Clean out ">", "[!WARNING]", "[!NOTE]"
        const cleanLines = calloutBuffer
          .map((line) =>
            line
              .replace(/^>\s?/, "")
              .replace(/\[!(WARNING|NOTE|TIP|IMPORTANT|CAUTION)\]/g, "")
              .trim()
          )
          .filter((line) => line.length > 0)

        let titleLine = "System Notice"
        let bodyLines = cleanLines

        if (cleanLines.length > 0) {
          const first = cleanLines[0]
          if (first.startsWith("**") && first.endsWith("**")) {
            titleLine = first.slice(2, -2).trim()
            bodyLines = cleanLines.slice(1)
          } else if (first.includes("Notice") || first.includes("Alert") || first.includes("Warning")) {
            titleLine = first.replace(/\*\*/g, "").trim()
            bodyLines = cleanLines.slice(1)
          } else if (isWarning) {
            titleLine = "Notice"
          }
        }

        elements.push(
          <div
            key={`callout-${elements.length}`}
            className={cn(
              "my-3 flex items-start gap-3 rounded-2xl border p-3.5 text-xs shadow-xs transition-all backdrop-blur-sm",
              isWarning
                ? "border-amber-500/35 bg-amber-500/10 text-amber-900 dark:border-amber-500/30 dark:bg-amber-950/30 dark:text-amber-200"
                : "border-primary/30 bg-primary/10 text-foreground"
            )}
          >
            {isWarning ? (
              <AlertTriangle className="size-4.5 shrink-0 text-amber-600 dark:text-amber-400 mt-0.5" />
            ) : (
              <ShieldCheck className="size-4.5 shrink-0 text-primary mt-0.5" />
            )}
            <div className="space-y-1 flex-1">
              <p className="font-bold text-foreground text-[12.5px] tracking-tight">
                {titleLine}
              </p>
              {bodyLines.map((bLine, bIdx) => (
                <p key={bIdx} className="text-[11.5px] leading-relaxed text-muted-foreground">
                  {renderInlineSpans(bLine)}
                </p>
              ))}
            </div>
          </div>
        )
        calloutBuffer = []
      }
    }

    for (let lIdx = 0; lIdx < lines.length; lIdx++) {
      const rawLine = lines[lIdx]
      const trimmed = rawLine.trim()

      if (!trimmed) {
        flushList()
        flushCallout()
        continue
      }

      // Horizontal Rule / Divider (--- or ***)
      if (/^(?:---+|\*\*\*+|___+)$/.test(trimmed)) {
        flushList()
        flushCallout()
        elements.push(
          <hr key={`hr-${lIdx}`} className="my-3 border-t border-border/60" />
        )
        continue
      }

      // Single-line Display Math: $$...$$ or \[...\]
      if (/^(\$\$|\\\[).+(\$\$|\\\])\$?$/.test(trimmed)) {
        flushList()
        flushCallout()
        const rawMath = trimmed
          .replace(/^(\$\$|\\\[)\s*/, "")
          .replace(/\s*(\${2,}|\\\])\$?$/, "")
        elements.push(
          <div key={`math-${lIdx}`} className="my-2.5 flex justify-center">
            {renderMath(rawMath, true)}
          </div>
        )
        continue
      }

      // Blockquotes and Alerts (> [!WARNING] or > **Title**)
      if (trimmed.startsWith(">")) {
        flushList()
        calloutBuffer.push(trimmed)
        continue
      } else {
        flushCallout()
      }

      // Heading 3: ### Title
      if (trimmed.startsWith("### ")) {
        flushList()
        elements.push(
          <h3
            key={`h3-${lIdx}`}
            className="mt-3.5 mb-1.5 font-bold text-foreground text-[14px] tracking-tight"
          >
            {renderInlineSpans(trimmed.replace(/^###\s*/, ""))}
          </h3>
        )
        continue
      }

      // Heading 2: ## Title
      if (trimmed.startsWith("## ")) {
        flushList()
        elements.push(
          <h2
            key={`h2-${lIdx}`}
            className="mt-4 mb-2 font-bold text-foreground text-[15px] tracking-tight border-b border-border/40 pb-1"
          >
            {renderInlineSpans(trimmed.replace(/^##\s*/, ""))}
          </h2>
        )
        continue
      }

      // Heading 1: # Title
      if (trimmed.startsWith("# ")) {
        flushList()
        elements.push(
          <h1
            key={`h1-${lIdx}`}
            className="mt-4 mb-2 font-bold text-foreground text-[16px] tracking-tight"
          >
            {renderInlineSpans(trimmed.replace(/^#\s*/, ""))}
          </h1>
        )
        continue
      }

      // List Item: - item, * item, • item, or numbered list
      if (/^([•\-\*]|\d+\.)\s+/.test(trimmed) && !trimmed.startsWith("*¹") && !trimmed.startsWith("*²")) {
        listBuffer.push(trimmed.replace(/^([•\-\*]|\d+\.)\s+/, ""))
        continue
      }

      flushList()

      // Table footnotes e.g. *¹ Previously reported as ... or *² Total revenues...
      if (/^(?:\\\*|\*?[¹²³*])/.test(trimmed)) {
        elements.push(
          <p
            key={`fn-${lIdx}`}
            className="my-1 font-mono text-[11px] italic text-muted-foreground/80 leading-normal"
          >
            {renderInlineSpans(trimmed)}
          </p>
        )
        continue
      }

      // Standard Paragraph
      elements.push(
        <p key={`p-${lIdx}`} className="my-1.5 leading-relaxed text-foreground/95">
          {renderInlineSpans(rawLine)}
        </p>
      )
    }

    flushList()
    flushCallout()
    return (
      <div key={blockKey} className="space-y-0.5">
        {elements}
      </div>
    )
  }

  // Format content with interactive GFM tables, math blocks, HoverCards, and citation chips
  function renderFormattedContent(text: string) {
    const hasGroundingWarning = text.includes("Grounding Verification Alert")

    // Match Markdown Tables OR Multi-line Display Math ($$...$$ or \[...\])
    const blockRegex = /((?:^|\n)\|[^\n]+\|\r?\n\|[\s:|-]+\|\r?\n(?:\|[^\n]+\|\r?\n?)+)|(\$\$[\s\S]+?\${2,}|\\\[[\s\S]+?\\\])/g
    const blocks: Array<{ type: "text" | "table" | "math"; content: string }> = []

    let lastIndex = 0
    let match: RegExpExecArray | null
    while ((match = blockRegex.exec(text)) !== null) {
      const start = match.index
      const end = blockRegex.lastIndex
      if (start > lastIndex) {
        blocks.push({ type: "text", content: text.slice(lastIndex, start) })
      }
      if (match[1]) {
        blocks.push({ type: "table", content: match[1].trim() })
      } else if (match[2]) {
        blocks.push({ type: "math", content: match[2].trim() })
      }
      lastIndex = end
    }
    if (lastIndex < text.length) {
      blocks.push({ type: "text", content: text.slice(lastIndex) })
    }

    let tableCounter = 1

    return (
      <>
        {blocks.map((block, idx) => {
          if (block.type === "table") {
            return (
              <FinancialTable
                key={idx}
                rawMarkdownTable={block.content}
                renderInlineFormatted={renderInlineSpans}
                tableIndex={tableCounter++}
              />
            )
          }
          if (block.type === "math") {
            const rawMath = block.content
              .replace(/^(\$\$|\\\[)\s*/, "")
              .replace(/\s*(\${2,}|\\\])\$?$/, "")
            return (
              <div key={idx} className="my-2.5 flex justify-center">
                {renderMath(rawMath, true)}
              </div>
            )
          }
          return renderTextBlock(block.content, idx)
        })}

        {hasGroundingWarning && (
          <div className="mt-3 flex items-start gap-2.5 rounded-xl border border-destructive/30 bg-destructive/10 p-3 text-xs text-destructive">
            <AlertTriangle className="size-4 shrink-0 text-destructive mt-0.5" />
            <div>
              <p className="font-semibold text-foreground">
                Grounding Verification Notice
              </p>
              <p className="text-[11px] text-muted-foreground mt-0.5">
                Some claims in this response could not be verified against the ingested SEC corpus. Unverified claims are flagged for analyst review.
              </p>
            </div>
          </div>
        )}
      </>
    )
  }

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
          "relative flex flex-col max-w-[85%]",
          isUser ? "items-end" : "items-start"
        )}
      >
        {/* Header bar with Sender (Assistant only) */}
        {!isUser && (
          <div className="mb-1 flex h-7 items-center gap-1.5 text-[11px] text-muted-foreground px-0.5 flex-row">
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
                <img
                  src="/gemini-logo.png"
                  alt="Gemini"
                  className="size-3 object-contain shrink-0"
                />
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
          {/* While generating: Uniform 1% -> 100% Segmented 10-Bar Indicator */}
          {shouldShowProgress ? (
            <div className="flex flex-col gap-2.5 py-1 select-none">
              {/* Interactive 10-Bar Segmented Progress Indicator */}
              <div
                className="inline-flex items-center gap-2.5 w-fit rounded-lg border border-border/60 bg-muted/40 px-2.5 py-1.5 shadow-2xs backdrop-blur-xs transition-all hover:border-primary/40 hover:bg-muted/70 cursor-pointer group/bars"
                title={`${progressInfo.percent}% complete · ${progressInfo.label} (Click to inspect telemetry)`}
                onClick={() => {
                  const el = document.getElementById("pipeline-telemetry-card")
                  if (el) {
                    el.scrollIntoView({ behavior: "smooth", block: "nearest" })
                  }
                }}
              >
                {/* Shortened 10-bar cluster */}
                <div className="flex items-center gap-1">
                  {Array.from({ length: 10 }).map((_, barIdx) => {
                    const isFilled = barIdx < progressInfo.filledBars
                    const isLeading = barIdx === progressInfo.filledBars - 1

                    return (
                      <span
                        key={barIdx}
                        className={cn(
                          "inline-block h-2.5 w-1 rounded-full transition-all duration-300",
                          isFilled
                            ? "bg-neutral-900 dark:bg-neutral-100 shadow-2xs group-hover/bars:scale-y-115 group-hover/bars:brightness-110"
                            : "bg-neutral-200 dark:bg-neutral-800/80 group-hover/bars:opacity-60",
                          isLeading && "animate-pulse ring-1 ring-foreground/50 shadow-xs"
                        )}
                      />
                    )
                  })}
                </div>

                {/* Progress Percentage & Step Indicator */}
                <div className="flex items-center gap-1.5 font-mono text-[11px]">
                  <span className="font-bold text-foreground">
                    {progressInfo.percent}%
                  </span>
                  <span className="text-muted-foreground font-medium text-[10.5px]">
                    · {progressInfo.label}
                  </span>
                </div>
              </div>

              {/* Live pipeline telemetry micro-description */}
              <p className="text-[11.5px] text-muted-foreground/85 font-normal leading-normal animate-pulse pl-0.5">
                {pipelineStatus?.message || "Executing hybrid keyword and vector retrieval across SEC 10-K filings..."}
              </p>
            </div>
          ) : (
            <div className={cn("break-words font-normal", isUser ? "whitespace-pre-wrap text-foreground" : "space-y-1 text-[13.5px]")}>
              {isUser ? (
                isEditing ? (
                  <div className="flex flex-col gap-2 w-full min-w-[280px] sm:min-w-[420px]">
                    <textarea
                      ref={textareaRef}
                      value={editText}
                      onChange={(e) => {
                        setEditText(e.target.value)
                        e.target.style.height = "auto"
                        e.target.style.height = `${Math.min(300, e.target.scrollHeight)}px`
                      }}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" && !e.shiftKey) {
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
              ) : (
                renderFormattedContent(message.content)
              )}
              {!isUser && isStreamingLast && (
                <span className="inline-block h-2.5 w-1 rounded-full animate-pulse bg-foreground align-middle ml-1" />
              )}
            </div>
          )}

          {/* Verified Sources Pill List */}
          {!isUser && message.citations && message.citations.length > 0 && (
            <div className="mt-3.5 pt-3 border-t border-border/50">
              <div className="flex items-center gap-1.5 text-[10.5px] font-semibold text-muted-foreground uppercase tracking-wider mb-2 font-mono">
                <ShieldCheck className="size-3.5 text-primary" />
                <span>Verified Sources ({message.citations.length})</span>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {message.citations.map((c) => (
                  <button
                    key={c.citation_index}
                    type="button"
                    onClick={() => onSelectCitation?.(c)}
                    className="flex items-center gap-1.5 rounded-lg border border-border/70 bg-muted/40 px-2.5 py-1 text-left text-[11px] text-muted-foreground transition-all hover:border-primary/40 hover:bg-muted hover:text-foreground cursor-pointer shadow-2xs"
                    title={c.snippet || "View source excerpt"}
                  >
                    <span className="font-mono text-[10px] font-bold text-primary">
                      [^{c.citation_index}]
                    </span>
                    <span className="font-medium text-foreground">
                      {c.ticker || "SEC"}
                    </span>
                    <span className="text-muted-foreground/80">
                      FY{c.fiscal_year || "10-K"}
                    </span>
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
              copied ? "opacity-100" : "opacity-0 group-hover:opacity-100"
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
