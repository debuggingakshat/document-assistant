import { Trash2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { type Thread } from "@/lib/api"

interface Props {
  threadPendingDelete: Thread | null
  setThreadPendingDelete: (thread: Thread | null) => void
  dontAskAgainDelete: boolean
  setDontAskAgainDelete: (checked: boolean) => void
  executeDelete: (id: string, remember: boolean) => void
}

export function DeleteChatDialog({
  threadPendingDelete,
  setThreadPendingDelete,
  dontAskAgainDelete,
  setDontAskAgainDelete,
  executeDelete,
}: Props) {
  return (
    <Dialog
      open={!!threadPendingDelete}
      onOpenChange={(open) => {
        if (!open) setThreadPendingDelete(null)
      }}
    >
      <DialogContent className="max-w-sm rounded-2xl p-5 border border-zinc-200 bg-white text-zinc-900 shadow-2xl dark:border-[#333333] dark:bg-[#1f1f1f] dark:text-[#ececec]">
        <DialogHeader className="gap-1.5">
          <div className="flex items-center gap-2">
            <div className="flex size-8 shrink-0 items-center justify-center rounded-xl bg-red-500/10 text-red-600 dark:text-red-400">
              <Trash2 className="size-4" />
            </div>
            <DialogTitle className="text-sm font-semibold">
              Delete conversation?
            </DialogTitle>
          </div>
          <DialogDescription className="text-xs text-muted-foreground pt-1 leading-relaxed">
            Are you sure you want to delete{" "}
            <span className="font-semibold text-foreground">
              "{threadPendingDelete?.title || "Untitled Analysis"}"
            </span>
            ? This conversation and its citations will be permanently removed.
          </DialogDescription>
        </DialogHeader>

        {/* "Don't ask me again" Checkbox */}
        <div className="my-2 rounded-xl border border-border/60 bg-muted/30 p-2.5 transition-colors hover:bg-muted/50">
          <label className="flex items-center gap-2.5 text-xs text-muted-foreground cursor-pointer select-none">
            <input
              type="checkbox"
              checked={dontAskAgainDelete}
              onChange={(e) => setDontAskAgainDelete(e.target.checked)}
              className="size-4 rounded border-border accent-primary cursor-pointer"
            />
            <span className="font-medium text-foreground text-[11.5px]">
              Don't ask me again on this device
            </span>
          </label>
        </div>

        <DialogFooter className="flex items-center gap-2 sm:justify-end pt-1">
          <Button
            variant="outline"
            size="sm"
            onClick={() => setThreadPendingDelete(null)}
            className="text-xs rounded-xl"
          >
            Cancel
          </Button>
          <Button
            variant="destructive"
            size="sm"
            onClick={() => {
              if (!threadPendingDelete) return
              const targetId = threadPendingDelete.id

              setThreadPendingDelete(null)
              void executeDelete(targetId, dontAskAgainDelete)
            }}
            className="text-xs rounded-xl bg-red-600 hover:bg-red-700 text-white font-medium"
          >
            Delete
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
