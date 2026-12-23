import { splitInline, unescapeInline } from "@/lib/inlineText"
import katex from "katex"
import { Badge } from "@/components/ui/badge"
import { FinancialTable } from "@/components/chat/FinancialTable"
import { highlightFinancialFigures } from "@/lib/highlightFinancialFigures"
import {
  HoverCard,
  HoverCardContent,
  HoverCardTrigger,
} from "@/components/ui/hover-card"
import { AlertTriangle, ExternalLink, ShieldCheck } from "lucide-react"
import type { Citation } from "@/lib/api"
import { citationDetails, citationQuote } from "@/lib/citations"
import { cn } from "@/lib/utils"

interface AnswerContentProps {
  text: string
  citationMap: ReadonlyMap<number, Citation>
  isStreamingLast?: boolean
  onSelectCitation?: (citation: Citation) => void
}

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
            : "inline-block max-w-full overflow-x-auto px-1 align-middle text-[13.5px]"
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

export function AnswerContent({
  text, citationMap, isStreamingLast, onSelectCitation,
}: AnswerContentProps) {
  // Render inline formatting (citations, bold, italics, code, math, superscripts)
  function renderInlineSpans(inlineText: string): React.ReactNode {
    const parts = splitInline(inlineText)
    return parts.map((part, i) => {
      if (!part) return null
      if (i % 2 === 0) return <span key={i}>{unescapeInline(part)}</span>

      // Inline LaTeX Math \( ... \)
      if (part.startsWith("\\(") && part.endsWith("\\)") && part.length >= 4) {
        return <span key={i}>{renderMath(unescapeInline(part.slice(2, -2)), false)}</span>
      }

      // Inline Math $ ... $
      if (part.startsWith("$") && part.endsWith("$") && part.length >= 3) {
        const inner = part.slice(1, -1)
        if (isLikelyMath(inner)) {
          return <span key={i}>{renderMath(unescapeInline(inner), false)}</span>
        }
        return (
          <span key={i}>
            ${renderInlineSpans(inner)}$
          </span>
        )
      }

      // Interactive Citation Chip [^n]
      const citMatch = part.match(/^\[\^(\d+)\]$/)
      if (citMatch) {
        const index = Number(citMatch[1])
        const cit = String(index) === citMatch[1] ? citationMap.get(index) : undefined
        if (!cit) {
          // Citation data arrives after the last text token.
          if (isStreamingLast) return <span key={i}>{part}</span>
          return (
            <span key={i} className="mx-0.5 rounded bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">
              {part} Source unavailable
            </span>
          )
        }

        return (
          <HoverCard key={i} openDelay={150} closeDelay={100}>
            <HoverCardTrigger asChild>
              <button
                type="button"
                aria-label={`View source ${cit.citation_index}, ${cit.ticker || cit.company_name || "filing"}`}
                aria-haspopup="dialog"
                onClick={(event) => {
                  event.currentTarget.focus({ preventScroll: true })
                  onSelectCitation?.(cit)
                }}
                className="inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 mx-0.5 font-mono text-[11px] font-semibold bg-primary/10 text-primary hover:bg-primary/20 hover:ring-1 hover:ring-primary/40 align-baseline cursor-pointer transition-all"
              >
                <span>[^{index}]</span>
                {cit.incomplete_excerpt && <span>Check excerpt</span>}
              </button>
            </HoverCardTrigger>
            <HoverCardContent className="w-88 space-y-2 text-left shadow-lg border border-border/80">
              <div className="flex items-center justify-between border-b border-border/60 pb-1.5">
                <div className="flex items-center gap-1.5 truncate">
                  <span className="flex size-5 shrink-0 items-center justify-center rounded bg-primary/10 font-mono text-[10px] font-bold text-primary border border-primary/25">
                    [^{index}]
                  </span>
                  <span className="font-semibold text-foreground truncate text-xs">
                    {cit.company_name || cit.ticker || "Source"}
                  </span>
                </div>
                {cit.ticker && <Badge variant="ticker">{cit.ticker}</Badge>}
              </div>

              <p className="font-mono text-[10px] text-muted-foreground truncate">
                {citationDetails(cit)}
              </p>

              {/* Cited Evidence with Highlighted Financial Figures */}
              <div className="rounded-md border border-primary/25 bg-primary/5 p-2.5 text-[11px] text-foreground/90 leading-relaxed max-h-28 overflow-y-auto">
                <span className="text-[9.5px] font-mono font-bold text-primary block mb-1 uppercase tracking-wider">
                  Filing excerpt
                </span>
                <p className="line-clamp-3 italic">
                  {highlightFinancialFigures(citationQuote(cit))}
                </p>
              </div>

              <div className="pt-0.5 flex items-center justify-between text-[10px] text-primary font-medium">
                <span>View source</span>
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
            {renderInlineSpans(part.slice(2, -2))}
          </strong>
        )
      }

      // Italic text *italic*
      if (part.startsWith("*") && part.endsWith("*") && part.length >= 2) {
        return (
          <em key={i} className="italic text-foreground/90">
            {renderInlineSpans(part.slice(1, -1))}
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
            {unescapeInline(part.slice(1, -1))}
          </code>
        )
      }

      return <span key={i}>{unescapeInline(part)}</span>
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
      if (/^([•*-]|\d+\.)\s+/.test(trimmed) && !trimmed.startsWith("*¹") && !trimmed.startsWith("*²")) {
        listBuffer.push(trimmed.replace(/^([•*-]|\d+\.)\s+/, ""))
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
    // Match Markdown Tables OR Multi-line Display Math ($$...$$ or \[...\])
    const blockRegex = /(^[ \t]*\|[^\n]+\|[ \t]*\r?\n[ \t]*\|[ \t:|-]+\|[ \t]*(?:\r?\n[ \t]*\|[^\n]*\|[ \t]*(?=\r?$))+)|(\$\$[\s\S]+?\${2,}|\\\[[\s\S]+?\\\])/gm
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
      </>
    )
  }

  return renderFormattedContent(text)
}
