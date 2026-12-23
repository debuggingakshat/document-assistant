import { highlightFinancialFigures } from "@/lib/highlightFinancialFigures"
import { useMemo, useRef, useState } from "react"
import {
  Building2,
  Calendar,
  Check,
  Coins,
  Copy,
  FileSpreadsheet,
  Hash,
  Layers,
  Sparkles,
} from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import { citationDetails, citationQuote, filingLink } from "@/lib/citations"
import type { Citation } from "@/lib/api"

interface SourcePassageSheetProps {
  citation: Citation | null
  onClose: () => void
}

export function SourcePassageSheet({ citation, onClose }: SourcePassageSheetProps) {
  const opener = useRef<HTMLElement | null>(null)
  const [copied, setCopied] = useState(false)
  const [showFullContext, setShowFullContext] = useState(false)

  const isOpen = citation !== null
  const url = filingLink(citation)
  const quoteText = citationQuote(citation)
  const fullText = citation?.full_context_text?.trim() || ""

  // Extract all distinct financial metrics from the quote or full text
  const keyFigures = useMemo(() => {
    const source = `${quoteText} ${fullText}`
    const matches = source.match(
      /(\$[\d,]+(?:\.\d+)?(?:\s*(?:billion|million|trillion))?|\b\d+(?:,\d{3})*(?:\.\d+)?%|\b\d+(?:,\d{3})*(?:\.\d+)?\s*(?:billion|million|shares)\b)/gi
    )
    if (!matches) return []
    return Array.from(new Set(matches.map((m) => m.trim()))).slice(0, 6)
  }, [quoteText, fullText])

  async function handleCopyQuote() {
    if (!quoteText) return
    try {
      await navigator.clipboard.writeText(quoteText)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      window.alert("Copy failed. Select the passage and copy it manually.")
    }
  }

  return (
    <Sheet open={isOpen} onOpenChange={(open) => !open && onClose()}>
      <SheetContent
        side="right"
        className="sm:max-w-xl flex flex-col p-0"
        onOpenAutoFocus={() => {
          opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
        }}
        onCloseAutoFocus={(event) => {
          if (opener.current?.isConnected) {
            event.preventDefault()
            opener.current.focus({ preventScroll: true })
          }
          setShowFullContext(false)
          setCopied(false)
        }}
      >
        {/* Sheet Header */}
        <SheetHeader className="p-5 pb-4 border-b border-border/60">
          <div className="flex items-center gap-2.5">
            <span className="flex size-8 items-center justify-center rounded-lg bg-primary/10 font-mono text-xs font-bold text-primary border border-primary/25">
              [^{citation?.citation_index}]
            </span>
            <div className="truncate">
              <div className="flex items-center gap-2">
                <SheetTitle className="text-sm font-semibold truncate">
                  {citation?.company_name || citation?.ticker || "SEC Filing Passage"}
                </SheetTitle>
                {citation?.ticker && (
                  <Badge variant="ticker">{citation.ticker}</Badge>
                )}
                {citation?.is_table && (
                  <Badge variant="table">
                    <FileSpreadsheet className="mr-1 size-3" />
                    Table
                  </Badge>
                )}
              </div>
              <SheetDescription className="text-[11px] text-muted-foreground mt-0.5 truncate">
                {citationDetails(citation)}
              </SheetDescription>
            </div>
          </div>
        </SheetHeader>

        {/* Scrollable Passage Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {citation?.incomplete_excerpt && (
            <p className="rounded-lg border border-amber-500/50 p-3 text-sm">
              This saved excerpt does not establish all the reported figures. Check the original filing.
            </p>
          )}
          {url && (
            <a href={url} target="_blank" rel="noopener noreferrer" className="inline-block text-sm text-primary underline">
              Open original SEC filing
            </a>
          )}
          {/* Metadata Cards */}
          <div className="grid grid-cols-2 gap-2 text-xs">
            <div className="flex items-center gap-2 rounded-xl border border-border/70 bg-card p-3 shadow-2xs">
              <Building2 className="size-3.5 text-muted-foreground shrink-0" />
              <div className="truncate">
                <span className="block text-[10px] text-muted-foreground font-mono">Company</span>
                <span className="font-medium text-foreground truncate">
                  {citation?.company_name || citation?.ticker || "—"}
                </span>
              </div>
            </div>

            <div className="flex items-center gap-2 rounded-xl border border-border/70 bg-card p-3 shadow-2xs">
              <Calendar className="size-3.5 text-muted-foreground shrink-0" />
              <div>
                <span className="block text-[10px] text-muted-foreground font-mono">Filing Date</span>
                <span className="font-medium text-foreground">
                  {citation?.filing_date || "Unavailable"}
                </span>
              </div>
            </div>

            <div className="col-span-2 flex items-center gap-2 rounded-xl border border-border/70 bg-card p-3 shadow-2xs">
              <Layers className="size-3.5 text-muted-foreground shrink-0" />
              <div className="truncate">
                <span className="block text-[10px] text-muted-foreground font-mono">Section Hierarchy</span>
                <span className="font-medium text-foreground truncate">
                  {citation?.section || "Unavailable"}
                </span>
              </div>
            </div>
          </div>

          {/* Key Extracted Figures Chip List */}
          {keyFigures.length > 0 && (
            <div className="rounded-xl border border-primary/30 bg-primary/5 p-3 space-y-2">
              <div className="flex items-center gap-1.5 text-[10.5px] font-mono font-bold text-primary uppercase tracking-wider">
                <Coins className="size-3.5" />
                <span>Figures found in source</span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {keyFigures.map((fig, idx) => (
                  <span
                    key={idx}
                    className="inline-flex items-center gap-1 rounded-md bg-card border border-primary/40 px-2 py-0.5 font-mono text-[11px] font-bold text-primary shadow-2xs"
                  >
                    <Sparkles className="size-2.5 opacity-70" />
                    {fig}
                  </span>
                ))}
              </div>
            </div>
          )}

          {/* Supporting Quote Box */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider font-mono">
                Filing excerpt
              </span>
              <Button
                variant="ghost"
                size="xs"
                onClick={() => void handleCopyQuote()}
                className="h-6 gap-1 text-[11px] text-primary"
              >
                {copied ? (
                  <>
                    <Check className="size-3 text-emerald-500" />
                    <span>Copied</span>
                  </>
                ) : (
                  <>
                    <Copy className="size-3" />
                    <span>Copy quote</span>
                  </>
                )}
              </Button>
            </div>

            <blockquote className="rounded-xl border-l-3 border-primary bg-primary/5 p-4 text-[13px] leading-relaxed text-foreground shadow-2xs break-words">
              “{highlightFinancialFigures(quoteText)}”
            </blockquote>
          </div>

          {fullText && fullText !== quoteText && (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider font-mono">
                  Surrounding context
                </span>
                <Button
                  variant="ghost"
                  size="xs"
                  aria-expanded={showFullContext}
                  onClick={() => setShowFullContext(!showFullContext)}
                  className="h-6 text-[11px] text-primary"
                >
                  {showFullContext ? "Show concise excerpt" : "Expand context"}
                </Button>
              </div>

              <div className="rounded-xl border border-border/80 bg-muted/30 p-4 font-mono text-xs leading-relaxed text-foreground whitespace-pre-wrap break-words max-h-96 overflow-y-auto">
                {highlightFinancialFigures(showFullContext ? fullText : quoteText)}
              </div>
            </div>
          )}

          {/* Provenance Audit Footer */}
          {citation?.chunk_id && (
            <div className="rounded-xl border border-border/70 bg-card p-3.5 text-[11px] text-muted-foreground space-y-1">
              <div className="flex items-center gap-1.5 font-semibold text-foreground font-mono">
                <Hash className="size-3.5 text-primary" />
                <span>Source chunk</span>
              </div>
              <p className="font-mono break-all">{citation.chunk_id}</p>
            </div>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}
