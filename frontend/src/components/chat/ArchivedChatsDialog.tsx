import { type MouseEvent } from "react"
import { ArchiveRestore, FolderArchive, Trash2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { type Thread } from "@/lib/api"

interface Props {
  showArchivedDialog: boolean
  setShowArchivedDialog: (open: boolean) => void
  loadingArchived: boolean
  archivedThreads: Thread[]
  handleToggleArchive: (event: MouseEvent, thread: Thread) => void
  handleRequestDelete: (event: MouseEvent, thread: Thread) => void
}

export function ArchivedChatsDialog({
  showArchivedDialog,
  setShowArchivedDialog,
  loadingArchived,
  archivedThreads,
  handleToggleArchive,
  handleRequestDelete,
}: Props) {
  return (
    <Dialog open={showArchivedDialog} onOpenChange={setShowArchivedDialog}>
      <DialogContent className="max-w-md rounded-2xl p-5">
        <DialogHeader>
          <div className="flex items-center gap-2">
            <FolderArchive className="size-4 text-primary" />
            <DialogTitle className="text-sm font-semibold">
              Archived Conversations
            </DialogTitle>
          </div>
          <DialogDescription className="text-xs">
            Discussions here are removed from your active sidebar. You can
            restore or permanently delete them at any time.
          </DialogDescription>
        </DialogHeader>

        <div className="max-h-72 overflow-y-auto space-y-1.5 my-2 pr-1">
          {loadingArchived ? (
            <div className="py-6 text-center text-xs text-muted-foreground animate-pulse">
              Loading archives...
            </div>
          ) : archivedThreads.length === 0 ? (
            <div className="py-6 text-center text-xs text-muted-foreground">
              No archived conversations found.
            </div>
          ) : (
            archivedThreads.map((thread) => (
              <div
                key={thread.id}
                className="flex items-center justify-between gap-2 rounded-xl border border-border/70 bg-card/60 p-2 text-xs transition-colors hover:bg-card"
              >
                <div className="min-w-0 flex-1">
                  <p className="truncate font-medium text-foreground">
                    {thread.title || "Untitled Analysis"}
                  </p>
                  <p className="text-[10px] text-muted-foreground">
                    {new Date(thread.updated_at || thread.created_at).toLocaleDateString()}
                  </p>
                </div>
                <div className="flex items-center gap-1">
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={(e) => void handleToggleArchive(e, thread)}
                    className="h-7 gap-1 px-2 text-[11px] hover:bg-accent"
                    title="Restore to active conversations"
                  >
                    <ArchiveRestore className="size-3" />
                    <span>Restore</span>
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={(e) => handleRequestDelete(e, thread)}
                    className="h-7 px-2 text-[11px] text-destructive hover:bg-destructive/10"
                    title="Delete permanently"
                  >
                    <Trash2 className="size-3" />
                  </Button>
                </div>
              </div>
            ))
          )}
        </div>

        <DialogFooter>
          <Button
            variant="outline"
            size="sm"
            onClick={() => setShowArchivedDialog(false)}
            className="w-full sm:w-auto text-xs"
          >
            Close
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
