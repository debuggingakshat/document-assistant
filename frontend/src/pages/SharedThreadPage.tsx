import { useEffect, useState } from "react"
import { Link, useParams } from "react-router-dom"
import { ArrowUpRight, Layers, Loader2, Share2 } from "lucide-react"
import { getSharedSnapshot, type Citation, type SharedSnapshotResponse } from "@/lib/api"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { MessageItem } from "@/components/chat/MessageItem"
import { SourcePassageSheet } from "@/components/chat/SourcePassageSheet"
import { ThemeToggle } from "@/components/chat/ThemeToggle"

export function SharedThreadPage() {
  const { shareId } = useParams<{ shareId: string }>()
  return shareId ? <Snapshot key={shareId} shareId={shareId} /> : null
}

function Snapshot({ shareId }: { shareId: string }) {
  const [snapshot, setSnapshot] = useState<SharedSnapshotResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [selectedCitation, setSelectedCitation] = useState<Citation | null>(null)

  useEffect(() => {
    let isMounted = true

    getSharedSnapshot(shareId)
      .then((data) => {
        if (isMounted) setSnapshot(data)
      })
      .catch((err) => {
        if (isMounted) {
          setError(
            err instanceof Error
              ? err.message
              : "Shared research thread not found or link has expired"
          )
        }
      })
      .finally(() => {
        if (isMounted) setLoading(false)
      })

    return () => {
      isMounted = false
    }
  }, [shareId])

  const turns = snapshot?.snapshot_payload?.turns || []
  const isSingleTurn = snapshot?.share_type === "single_turn"

  return (
    <div className="min-h-screen flex flex-col bg-background text-foreground">
      {/* Top Header Bar */}
      <header className="sticky top-0 z-40 flex h-14 shrink-0 items-center justify-between border-b border-border/80 bg-background/95 backdrop-blur-md px-4 sm:px-8 select-none">
        <div className="flex items-center gap-3">
          <Link
            to="/"
            className="flex items-center shrink-0 hover:opacity-85 transition-opacity"
            title="Meridian Research Document Assistant"
          >
            <img
              src="/meridian-logo-light.png"
              alt="Meridian Research"
              className="h-7 sm:h-7.5 w-auto object-contain dark:hidden"
            />
            <img
              src="/meridian-logo-dark.png"
              alt="Meridian Research"
              className="h-7 sm:h-7.5 w-auto object-contain hidden dark:block"
            />
          </Link>

          <div className="hidden sm:block h-4 w-px bg-border/60" />

          <Badge variant="secondary" className="hidden sm:inline-flex text-[11px] font-mono gap-1.5 py-0.5">
            <Share2 className="size-3 text-primary" />
            <span>{isSingleTurn ? "Shared Response" : "Shared Research Thread"}</span>
          </Badge>
        </div>

        <div className="flex items-center gap-3">
          <ThemeToggle />

          <Button asChild size="sm" className="h-8 gap-1.5 px-3 text-xs font-medium cursor-pointer shadow-xs">
            <Link to="/">
              <span className="max-sm:sr-only">New Research</span>
              <ArrowUpRight className="size-3.5" />
            </Link>
          </Button>
        </div>
      </header>

      {/* Main Container */}
      <main className="flex-1 w-full max-w-3xl mx-auto px-4 py-8 sm:px-6">
        {loading ? (
          <div className="flex h-64 flex-col items-center justify-center gap-3 text-xs text-muted-foreground">
            <Loader2 className="size-6 animate-spin text-primary" />
            <span>Loading verified SEC research snapshot...</span>
          </div>
        ) : error || !snapshot ? (
          <div className="flex flex-col items-center justify-center py-16 text-center">
            <div className="size-12 rounded-2xl bg-destructive/10 text-destructive flex items-center justify-center mb-3">
              <Layers className="size-6" />
            </div>
            <h1 className="text-base font-semibold text-foreground">Snapshot Not Found</h1>
            <p className="mt-1 text-xs text-muted-foreground max-w-sm">
              {error || "This shared research thread does not exist or may have been unshared."}
            </p>
            <Button asChild variant="outline" size="sm" className="mt-4 text-xs">
              <Link to="/">Return to Document Assistant</Link>
            </Button>
          </div>
        ) : (
          <div className="flex flex-col gap-6">
            {/* Rendered Turns */}
            <div className="space-y-6">
              {turns.map((turn, idx) => (
                <div key={idx} className="space-y-4">
                  {turn.user_message && (
                    <MessageItem message={turn.user_message} readOnly />
                  )}
                  {turn.assistant_message && (
                    <MessageItem
                      message={turn.assistant_message}
                      readOnly
                      onSelectCitation={(cit) => setSelectedCitation(cit)}
                    />
                  )}
                </div>
              ))}
            </div>
          </div>
        )}
      </main>

      {/* Interactive Citation Inspection Slide-over Sheet */}
      <SourcePassageSheet
        citation={selectedCitation}
        onClose={() => setSelectedCitation(null)}
      />
    </div>
  )
}

