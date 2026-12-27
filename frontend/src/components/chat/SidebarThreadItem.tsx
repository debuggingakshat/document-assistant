import { type KeyboardEvent, type MouseEvent } from "react"
import { Link } from "react-router-dom"
import { Archive, Check, Link2Off, MessageSquare, MoreHorizontal, Pencil, Pin, Trash2, X } from "lucide-react"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { revokeThreadShares, type Thread } from "@/lib/api"
import { cn } from "@/lib/utils"

interface Props {
  thread: Thread
  activeThreadId?: string
  editingThreadId: string | null
  editTitle: string
  setEditTitle: (title: string) => void
  savingEdit: boolean
  handleSaveRename: (event: MouseEvent | KeyboardEvent, id: string) => void
  handleCancelRename: (event?: MouseEvent) => void
  handleStartRename: (event: MouseEvent, thread: Thread) => void
  handleTogglePin: (event: MouseEvent, thread: Thread) => void
  onSelectThread?: () => void
  handleToggleArchive: (event: MouseEvent, thread: Thread) => void
  handleRequestDelete: (event: MouseEvent, thread: Thread) => void
}

export function SidebarThreadItem({
  thread,
  activeThreadId,
  editingThreadId,
  editTitle,
  setEditTitle,
  savingEdit,
  handleSaveRename,
  handleCancelRename,
  handleStartRename,
  handleTogglePin,
  onSelectThread,
  handleToggleArchive,
  handleRequestDelete,
}: Props) {
  const isActive = thread.id === activeThreadId
  const isEditing = thread.id === editingThreadId

  if (isEditing) {
    return (
      <div
        key={thread.id}
        className="flex items-center gap-1.5 rounded-lg border border-primary/40 bg-card p-1.5 shadow-2xs"
      >
        <input
          type="text"
          aria-label="Conversation title"
          maxLength={500}
          value={editTitle}
          onChange={(e) => setEditTitle(e.target.value)}
          onKeyDown={(e) => {
            if (!e.nativeEvent.isComposing && e.key === "Enter") void handleSaveRename(e, thread.id)
            if (e.key === "Escape") handleCancelRename()
          }}
          autoFocus
          disabled={savingEdit}
          className="min-w-0 flex-1 bg-transparent px-1.5 text-xs text-foreground outline-none"
        />
        <button
          type="button"
          onClick={(e) => void handleSaveRename(e, thread.id)}
          disabled={savingEdit || !editTitle.trim()}
          className="rounded p-1 text-muted-foreground hover:text-foreground cursor-pointer"
          title="Save"
        >
          <Check className="size-3 text-emerald-500" />
        </button>
        <button
          type="button"
          onClick={handleCancelRename}
          disabled={savingEdit}
          className="rounded p-1 text-muted-foreground hover:text-foreground cursor-pointer"
          title="Cancel"
        >
          <X className="size-3" />
        </button>
      </div>
    )
  }

  return (
    <div
      key={thread.id}
      className={cn(
        "group relative flex items-center justify-between gap-1.5 rounded-lg px-2.5 py-1.5 text-xs transition-colors w-full min-w-0 overflow-hidden",
        isActive
          ? "bg-accent font-medium text-accent-foreground shadow-2xs"
          : "text-muted-foreground hover:bg-muted/70 hover:text-foreground"
      )}
    >
      <Link
        to={`/chat/${thread.id}`}
        aria-current={isActive ? "page" : undefined}
        onClick={(event) => {
          onSelectThread?.()
          if (isActive && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
            event.preventDefault()
          }
        }}
        className="flex min-w-0 flex-1 items-center gap-2 overflow-hidden"
      >
        <MessageSquare
          className={cn(
            "size-3.5 shrink-0 transition-colors",
            isActive ? "text-primary" : "opacity-60 group-hover:opacity-100"
          )}
        />
        <span
          className="truncate min-w-0 flex-1 block"
          title={thread.title || "Untitled Analysis"}
        >
          {thread.title || "Untitled Analysis"}
        </span>
      </Link>

      {/* Right-hand Action Area: 3 dots menu and active white dot */}
      <div className="flex shrink-0 items-center gap-1 ml-auto pl-1">
        <div className="relative flex size-6 shrink-0 items-center justify-center">
          {/* Thread Actions Dropdown Menu (Glitch-free popper anchor with solid charcoal styling) */}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation()
                }}
                className={cn(
                  "flex size-6 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-opacity hover:bg-muted hover:text-foreground cursor-pointer outline-none",
                  // Visible on group hover, when menu is open, or on focus
                  "opacity-0 max-md:opacity-100 group-hover:opacity-100 data-[state=open]:opacity-100 focus:opacity-100"
                )}
                aria-label={`Options for ${thread.title || "Untitled Analysis"}`}
                title="Thread options"
              >
                <MoreHorizontal className="size-3.5" />
              </button>
            </DropdownMenuTrigger>

            <DropdownMenuContent
              side="bottom"
              align="end"
              sideOffset={6}
              className="w-48 rounded-2xl border border-zinc-200 bg-white p-1.5 text-zinc-900 shadow-xl dark:border-[#333333] dark:bg-[#212121] dark:text-[#ececec] dark:shadow-2xl dark:shadow-black/80"
            >
              <DropdownMenuItem
                onClick={(e) => handleStartRename(e, thread)}
                className="cursor-pointer gap-2.5 rounded-xl px-2.5 py-2 text-xs font-medium text-zinc-800 transition-colors hover:bg-zinc-100 hover:text-zinc-950 dark:text-[#ececec] dark:hover:bg-[#2c2c2c] dark:hover:text-white"
              >
                <Pencil className="size-3.5 opacity-80" />
                <span>Rename</span>
              </DropdownMenuItem>

              <DropdownMenuItem
                onClick={(e) => void handleTogglePin(e, thread)}
                className="cursor-pointer gap-2.5 rounded-xl px-2.5 py-2 text-xs font-medium text-zinc-800 transition-colors hover:bg-zinc-100 hover:text-zinc-950 dark:text-[#ececec] dark:hover:bg-[#2c2c2c] dark:hover:text-white"
              >
                <Pin
                  className={cn(
                    "size-3.5 opacity-80",
                    thread.is_pinned && "fill-current text-primary"
                  )}
                />
                <span>{thread.is_pinned ? "Unpin" : "Pin"}</span>
              </DropdownMenuItem>

              <DropdownMenuSeparator className="my-1 -mx-1 h-px bg-zinc-200 dark:bg-[#333333]" />

              <DropdownMenuItem
                onClick={(e) => void handleToggleArchive(e, thread)}
                className="cursor-pointer gap-2.5 rounded-xl px-2.5 py-2 text-xs font-medium text-zinc-800 transition-colors hover:bg-zinc-100 hover:text-zinc-950 dark:text-[#ececec] dark:hover:bg-[#2c2c2c] dark:hover:text-white"
              >
                <Archive className="size-3.5 opacity-80" />
                <span>Archive</span>
              </DropdownMenuItem>

              <DropdownMenuItem
                onSelect={async () => {
                  if (!window.confirm(`Revoke all public links for "${thread.title || "Untitled Analysis"}"? Your private conversation will remain.`)) return
                  try {
                    await revokeThreadShares(thread.id)
                    window.alert("All public links for this conversation have been revoked.")
                  } catch {
                    window.alert("Could not verify revocation. Please try again.")
                  }
                }}
                className="cursor-pointer gap-2.5 rounded-xl px-2.5 py-2 text-xs font-medium"
              >
                <Link2Off className="size-3.5 opacity-80" />
                <span>Revoke all links</span>
              </DropdownMenuItem>

              <DropdownMenuItem
                onClick={(e) => handleRequestDelete(e, thread)}
                className="cursor-pointer gap-2.5 rounded-xl px-2.5 py-2 text-xs font-medium text-red-600 transition-colors hover:bg-red-500/10 hover:text-red-700 dark:text-[#ef4444] dark:hover:bg-red-500/15 dark:hover:text-[#f87171]"
              >
                <Trash2 className="size-3.5" />
                <span>Delete</span>
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>

          {/* Active indicator white dot: centered in the 24px box, visible when active and not hovering */}
          {isActive && !isEditing && (
            <span className="pointer-events-none absolute size-1.5 rounded-full bg-primary transition-opacity group-hover:opacity-0" />
          )}
        </div>
      </div>
    </div>
  )
}
