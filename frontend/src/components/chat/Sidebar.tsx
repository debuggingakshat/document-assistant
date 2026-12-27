import { filterThreads, groupThreads } from "@/lib/threadList"
import { formatRelativeTime } from "@/lib/dateUtils"
import { useMemo, useLayoutEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from "react"
import { useNavigate } from "react-router-dom"
import { Archive, FolderArchive, LogOut, MessageCircle, MessageSquare, MoreHorizontal, PanelLeftClose, PanelLeftOpen, Pin, Plus, Search, SquarePen, Trash2, X } from "lucide-react"
import { Avatar, AvatarFallback } from "@/components/ui/avatar"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { deleteThread, updateThread, type Thread } from "@/lib/api"
import { useAuth } from "@/lib/auth"
import { cn } from "@/lib/utils"

import { SidebarThreadItem } from "@/components/chat/SidebarThreadItem"
import { ArchivedChatsDialog } from "@/components/chat/ArchivedChatsDialog"
import { DeleteChatDialog } from "@/components/chat/DeleteChatDialog"
import { useSidebarResize } from "@/components/chat/useSidebarResize"
import { useSidebarThreads } from "@/components/chat/useSidebarThreads"

interface SidebarProps {
  activeThreadId?: string
  isCollapsed?: boolean
  onSelectThread?: () => void
  onToggleCollapse?: () => void
}

export function Sidebar({
  activeThreadId,
  isCollapsed = false,
  onSelectThread,
  onToggleCollapse,
}: SidebarProps) {
  const navigate = useNavigate()
  const toggleRef = useRef<HTMLButtonElement>(null)
  const previousCollapsed = useRef(isCollapsed)
  useLayoutEffect(() => {
    if (previousCollapsed.current !== isCollapsed) toggleRef.current?.focus()
    previousCollapsed.current = isCollapsed
  }, [isCollapsed])
  const { user, signOut } = useAuth()
  const deletePreference = `meridian_skip_delete_confirm:${user?.id}`

  const { threads, archivedThreads, loading, loadingArchived, handleRefreshArchived, replaceThread } = useSidebarThreads()
  const { sidebarWidth, setSidebarWidth, isResizing, handleStartResize, handleResetResize } = useSidebarResize(onToggleCollapse)
  const [searchQuery, setSearchQuery] = useState("")

  // Collapsed rail popover states
  const [railSearchOpen, setRailSearchOpen] = useState(false)
  const [railSearchQuery, setRailSearchQuery] = useState("")
  const [railPinOpen, setRailPinOpen] = useState(false)
  const [railRecentOpen, setRailRecentOpen] = useState(false)
  const [isEdgeHovered, setIsEdgeHovered] = useState(false)

  // Inline rename state
  const [editingThreadId, setEditingThreadId] = useState<string | null>(null)
  const [editTitle, setEditTitle] = useState("")
  const [savingEdit, setSavingEdit] = useState(false)
  const pending = useRef(new Set<string>())
  const currentThread = useRef(activeThreadId)
  useLayoutEffect(() => {
    currentThread.current = activeThreadId
    return () => { currentThread.current = undefined }
  }, [activeThreadId])

  async function changeThread(id: string, action: () => Promise<void>) {
    if (pending.current.has(id)) {
      window.alert("A change to this conversation is still saving.")
      return
    }
    pending.current.add(id)
    try {
      await action()
    } catch {
      window.alert("Could not confirm the change. Refresh before trying again.")
    } finally {
      pending.current.delete(id)
    }
  }
  // Delete confirmation states (Big Tech pattern: ask every time vs never ask again)
  const [threadPendingDelete, setThreadPendingDelete] = useState<Thread | null>(null)
  const [dontAskAgainDelete, setDontAskAgainDelete] = useState<boolean>(false)
  const [skipDeleteConfirm, setSkipDeleteConfirm] = useState<boolean>(() => {
    if (typeof window !== "undefined") {
      return localStorage.getItem(deletePreference) === "true"
    }
    return false
  })

  // Archived dialog state
  const [showArchivedDialog, setShowArchivedDialog] = useState(false)

  // Filtered threads for collapsed rail popovers
  const railSearchResults = useMemo(() => {
    if (!railSearchQuery.trim()) return threads.slice(0, 10)
    return filterThreads(threads, railSearchQuery)
  }, [threads, railSearchQuery])

  const recentTenThreads = useMemo(() => threads.slice(0, 10), [threads])

  const filteredThreads = useMemo(() => filterThreads(threads, searchQuery), [threads, searchQuery])
  const { pinnedThreads, todayThreads, weekThreads, olderThreads } = useMemo(
    () => groupThreads(filteredThreads),
    [filteredThreads]
  )

  function handleNewChat() {
    onSelectThread?.()
    setSearchQuery("")
    navigate("/", { replace: true })
  }

  function handleStartRename(e: MouseEvent, thread: Thread) {
    e.preventDefault()
    e.stopPropagation()
    if (savingEdit) return
    setEditingThreadId(thread.id)
    setEditTitle(thread.title || "")
  }

  function handleCancelRename(e?: MouseEvent) {
    if (e) {
      e.preventDefault()
      e.stopPropagation()
    }
    setEditingThreadId(null)
    setEditTitle("")
  }

  async function handleSaveRename(e: MouseEvent | KeyboardEvent, threadId: string) {
    e.preventDefault()
    e.stopPropagation()
    const trimmed = editTitle.trim()
    if (!trimmed || savingEdit) return

    setSavingEdit(true)
    await changeThread(threadId, async () => {
      const updated = await updateThread(threadId, { title: trimmed })
      replaceThread(threadId, updated)
      setEditingThreadId(null)
      setEditTitle("")
    })
    setSavingEdit(false)
  }

  async function handleTogglePin(e: MouseEvent, thread: Thread) {
    e.preventDefault()
    e.stopPropagation()
    await changeThread(thread.id, async () => {
      const updated = await updateThread(thread.id, { is_pinned: !thread.is_pinned })
      replaceThread(thread.id, updated)
    })
  }

  async function handleToggleArchive(e: MouseEvent, thread: Thread) {
    e.preventDefault()
    e.stopPropagation()
    await changeThread(thread.id, async () => {
      const updated = await updateThread(thread.id, { is_archived: !thread.is_archived })
      replaceThread(thread.id, updated)
      if (updated.is_archived && currentThread.current === thread.id) {
        navigate("/", { replace: true })
      }
    })
  }

  function handleRequestDelete(e: MouseEvent, thread: Thread) {
    e.preventDefault()
    e.stopPropagation()

    if (skipDeleteConfirm || localStorage.getItem(deletePreference) === "true") {
      void executeDelete(thread.id)
      return
    }

    setThreadPendingDelete(thread)
    setDontAskAgainDelete(false)
  }

  async function executeDelete(threadId: string, remember = false) {
    await changeThread(threadId, async () => {
      await deleteThread(threadId)
      replaceThread(threadId)
      if (currentThread.current === threadId) navigate("/", { replace: true })
      if (remember) {
        localStorage.setItem(deletePreference, "true")
        setSkipDeleteConfirm(true)
      }
    })
  }

  function renderThreadItem(thread: Thread) {
    return (
      <SidebarThreadItem
        key={thread.id}
        thread={thread}
        activeThreadId={activeThreadId}
        editingThreadId={editingThreadId}
        editTitle={editTitle}
        setEditTitle={setEditTitle}
        savingEdit={savingEdit}
        handleSaveRename={handleSaveRename}
        handleCancelRename={handleCancelRename}
        handleStartRename={handleStartRename}
        handleTogglePin={handleTogglePin}
        onSelectThread={onSelectThread}
        handleToggleArchive={handleToggleArchive}
        handleRequestDelete={handleRequestDelete}
      />
    )
  }

  const deleteSetting = (
    <DropdownMenuItem
      onClick={() => {
        const current = localStorage.getItem(deletePreference) === "true"
        if (current) {
          localStorage.removeItem(deletePreference)
          setSkipDeleteConfirm(false)
        } else {
          localStorage.setItem(deletePreference, "true")
          setSkipDeleteConfirm(true)
        }
      }}
      className="cursor-pointer gap-2.5 rounded-xl px-2.5 py-2 text-xs font-medium text-zinc-800 transition-colors hover:bg-zinc-100 dark:text-[#ececec] dark:hover:bg-[#2c2c2c]"
    >
      <Trash2 className="size-3.5 opacity-80" />
      <div className="flex flex-1 items-center justify-between">
        <span>Confirm deletions</span>
        <span className="text-[10px] text-muted-foreground font-mono">
          {!skipDeleteConfirm ? "Always" : "Never"}
        </span>
      </div>
    </DropdownMenuItem>
  )

  const userInitials = user?.email ? user.email.slice(0, 2).toUpperCase() : "AN"

  // ---------------------------------------------------------------------------
  // Collapsed Rail View (w-14 / 56px)
  // ---------------------------------------------------------------------------
  return (
    <>
      {isCollapsed ? (
      <aside className="relative flex h-dvh w-14 shrink-0 flex-col justify-between border-r border-border/80 bg-sidebar py-3 transition-all select-none">
        {/* Edge hover/drag sensor: when user hovers mouse near the border to drag open */}
        <div
          onMouseEnter={() => setIsEdgeHovered(true)}
          onMouseLeave={() => setIsEdgeHovered(false)}
          onClick={onToggleCollapse}
          className="group/edge absolute -right-2 top-0 z-30 h-full w-4 cursor-pointer flex items-center justify-center"
          title="Click to open sidebar (⌘B)"
        >
          <div
            className={cn(
              "h-12 w-0.5 rounded-full transition-all duration-200",
              isEdgeHovered ? "bg-muted-foreground/40 opacity-100" : "bg-transparent opacity-0"
            )}
          />
        </div>

        {/* Top Icons */}
        <div className="flex flex-col items-center">
          {/* Logo Emblem Button (switches to PanelLeftOpen on logo hover OR border hover) */}
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                type="button"
                ref={toggleRef}
                aria-expanded={!isCollapsed}
                onClick={onToggleCollapse}
                className={cn(
                  "group relative flex size-9 items-center justify-center rounded-xl text-muted-foreground transition-all hover:bg-muted/70 hover:text-foreground cursor-pointer outline-none",
                  isEdgeHovered && "bg-muted/80 text-foreground ring-1 ring-border shadow-xs"
                )}
              >
                {/* Logo emblem - visible by default, smooth fade-out on hover or edge hover */}
                <div
                  className={cn(
                    "absolute inset-0 flex items-center justify-center transition-all duration-200",
                    isEdgeHovered
                      ? "opacity-0 scale-90"
                      : "opacity-100 scale-100 group-hover:opacity-0 group-hover:scale-90"
                  )}
                >
                  <img
                    src="/meridian-emblem-light.png"
                    alt="Meridian Research"
                    className="size-7.5 object-contain dark:hidden"
                  />
                  <img
                    src="/meridian-emblem-dark.png"
                    alt="Meridian Research"
                    className="size-7.5 object-contain hidden dark:block"
                  />
                </div>

                {/* Open sidebar icon - reveals smoothly on hover or edge hover */}
                <div
                  className={cn(
                    "absolute inset-0 flex items-center justify-center transition-all duration-200",
                    isEdgeHovered
                      ? "opacity-100 scale-100"
                      : "opacity-0 scale-90 group-hover:opacity-100 group-hover:scale-100"
                  )}
                >
                  <PanelLeftOpen className="size-4 text-foreground" />
                </div>
                <span className="sr-only">Expand sidebar (⌘B)</span>
              </button>
            </TooltipTrigger>
            <TooltipContent side="right">Expand sidebar (⌘B)</TooltipContent>
          </Tooltip>

          {/* Action icons: Plus, Search, Pin, Recent evenly spaced with slight distance from logo */}
          <div className="mt-4 flex flex-col items-center gap-2">
            {/* New Thread Button - SquarePen icon matching utility suite */}
            <Tooltip>
              <TooltipTrigger asChild>
                <button
                  type="button"
                  onClick={() => void handleNewChat()}
                  className="group relative flex size-9 items-center justify-center rounded-xl text-muted-foreground transition-all hover:bg-muted/70 hover:text-foreground cursor-pointer outline-none"
                  aria-label="New research thread"
                >
                  <SquarePen className="size-4" />
                </button>
              </TooltipTrigger>
              <TooltipContent side="right">New thread</TooltipContent>
            </Tooltip>
            {/* 1. Search Popover */}
            <Popover open={railSearchOpen} onOpenChange={setRailSearchOpen}>
              <Tooltip open={railSearchOpen ? false : undefined}>
                <TooltipTrigger asChild>
                  <PopoverTrigger asChild>
                    <button
                      type="button"
                      className={cn(
                        "group relative flex size-9 items-center justify-center rounded-xl text-muted-foreground transition-all hover:bg-muted/70 hover:text-foreground cursor-pointer outline-none",
                        railSearchOpen && "bg-muted text-foreground"
                      )}
                      aria-label="Search conversations"
                    >
                      <Search className="size-4" />
                    </button>
                  </PopoverTrigger>
                </TooltipTrigger>
                <TooltipContent side="right">Search</TooltipContent>
              </Tooltip>
              <PopoverContent
                side="right"
                align="start"
                sideOffset={12}
                className="w-80 p-3"
              >
                <div className="flex items-center gap-2 border-b border-border/70 pb-2 px-1">
                  <Search className="size-3.5 text-muted-foreground shrink-0" />
                  <input
                    type="text"
                    aria-label="Search conversations" placeholder="Search conversations..."
                    value={railSearchQuery}
                    onChange={(e) => setRailSearchQuery(e.target.value)}
                    className="w-full bg-transparent text-xs text-foreground placeholder:text-muted-foreground/70 outline-none"
                    autoFocus
                  />
                  {railSearchQuery && (
                    <button
                      type="button"
                      aria-label="Clear search" onClick={() => setRailSearchQuery("")}
                      className="text-muted-foreground hover:text-foreground cursor-pointer p-0.5"
                    >
                      <X className="size-3" />
                    </button>
                  )}
                </div>

                <div className="pt-2">
                  <div className="flex items-center justify-between px-2 pb-1.5 text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">
                    <span>{railSearchQuery.trim() ? "Search Results" : "Recent"}</span>
                    <span className="font-mono text-[9px]">{railSearchResults.length}</span>
                  </div>
                  <div className="flex flex-col gap-0.5 max-h-72 overflow-y-auto">
                    {railSearchResults.length === 0 ? (
                      <div className="py-6 text-center text-xs text-muted-foreground">
                        No conversations found
                      </div>
                    ) : (
                      railSearchResults.map((t) => {
                        const isActive = t.id === activeThreadId
                        return (
                          <button
                            key={t.id}
                            type="button"
                            onClick={() => {
                              if (!isActive) navigate(`/chat/${t.id}`)
                              setRailSearchOpen(false)
                            }}
                            className={cn(
                              "group flex w-full items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-left text-xs transition-colors cursor-pointer",
                              isActive
                                ? "bg-accent text-accent-foreground font-medium"
                                : "text-foreground hover:bg-muted/70 dark:hover:bg-[#2c2c2c]"
                            )}
                          >
                            <div className="flex items-center gap-2 min-w-0 flex-1">
                              <MessageSquare className="size-3.5 shrink-0 text-muted-foreground group-hover:text-foreground" />
                              <span className="truncate">{t.title || "Untitled Analysis"}</span>
                            </div>
                            <div className="flex items-center gap-1.5 shrink-0">
                              <span className="text-[10px] text-muted-foreground font-mono">
                                {formatRelativeTime(t.updated_at || t.created_at)}
                              </span>
                            </div>
                          </button>
                        )
                      })
                    )}
                  </div>
                </div>
              </PopoverContent>
            </Popover>

            {/* 2. Pin Popover */}
            <Popover open={railPinOpen} onOpenChange={setRailPinOpen}>
              <Tooltip open={railPinOpen ? false : undefined}>
                <TooltipTrigger asChild>
                  <PopoverTrigger asChild>
                    <button
                      type="button"
                      className={cn(
                        "group relative flex size-9 items-center justify-center rounded-xl text-muted-foreground transition-all hover:bg-muted/70 hover:text-foreground cursor-pointer outline-none",
                        railPinOpen && "bg-muted text-foreground"
                      )}
                      aria-label="Pinned conversations"
                    >
                      <Pin className="size-4" />
                    </button>
                  </PopoverTrigger>
                </TooltipTrigger>
                <TooltipContent side="right">Pinned</TooltipContent>
              </Tooltip>
              <PopoverContent
                side="right"
                align="start"
                sideOffset={12}
                className="w-80 p-3"
              >
                <div className="flex items-center justify-between border-b border-border/70 pb-2 px-1">
                  <div className="flex items-center gap-2">
                    <Pin className="size-3.5 text-foreground" />
                    <span className="text-xs font-semibold text-foreground">Pinned Conversations</span>
                  </div>
                  <Badge variant="secondary" className="text-[10px] px-1.5 py-0 h-4 font-mono">
                    {pinnedThreads.length}
                  </Badge>
                </div>

                <div className="pt-2">
                  <div className="flex flex-col gap-0.5 max-h-72 overflow-y-auto">
                    {pinnedThreads.length === 0 ? (
                      <div className="py-8 px-4 text-center">
                        <Pin className="size-6 text-muted-foreground/40 mx-auto mb-2" />
                        <p className="text-xs font-medium text-foreground">No pinned conversations</p>
                        <p className="text-[11px] text-muted-foreground mt-0.5">
                          Pin threads from the full sidebar to access them quickly here.
                        </p>
                      </div>
                    ) : (
                      pinnedThreads.map((t) => {
                        const isActive = t.id === activeThreadId
                        return (
                          <button
                            key={t.id}
                            type="button"
                            onClick={() => {
                              if (!isActive) navigate(`/chat/${t.id}`)
                              setRailPinOpen(false)
                            }}
                            className={cn(
                              "group flex w-full items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-left text-xs transition-colors cursor-pointer",
                              isActive
                                ? "bg-accent text-accent-foreground font-medium"
                                : "text-foreground hover:bg-muted/70 dark:hover:bg-[#2c2c2c]"
                            )}
                          >
                            <div className="flex items-center gap-2 min-w-0 flex-1">
                              <Pin className="size-3.5 shrink-0 text-muted-foreground group-hover:text-foreground" />
                              <span className="truncate">{t.title || "Untitled Analysis"}</span>
                            </div>
                            <span className="text-[10px] text-muted-foreground font-mono shrink-0">
                              {formatRelativeTime(t.updated_at || t.created_at)}
                            </span>
                          </button>
                        )
                      })
                    )}
                  </div>
                </div>
              </PopoverContent>
            </Popover>

            {/* 3. Recent Conversations Popover (10 most recent conversations without opening sidebar) */}
            <Popover open={railRecentOpen} onOpenChange={setRailRecentOpen}>
              <Tooltip open={railRecentOpen ? false : undefined}>
                <TooltipTrigger asChild>
                  <PopoverTrigger asChild>
                    <button
                      type="button"
                      className={cn(
                        "group relative flex size-9 items-center justify-center rounded-xl text-muted-foreground transition-all hover:bg-muted/70 hover:text-foreground cursor-pointer outline-none",
                        railRecentOpen && "bg-muted text-foreground"
                      )}
                      aria-label="Recent conversations"
                    >
                      <MessageCircle className="size-4" />
                    </button>
                  </PopoverTrigger>
                </TooltipTrigger>
                <TooltipContent side="right">Recents</TooltipContent>
              </Tooltip>
              <PopoverContent
                side="right"
                align="start"
                sideOffset={12}
                className="w-52 p-2"
              >
                <div className="border-b border-border/70 pb-1.5 px-1.5">
                  <span className="text-xs font-semibold text-foreground">Recents</span>
                </div>

                <div className="pt-1.5">
                  <div className="flex flex-col gap-0.5 max-h-80 overflow-y-auto">
                    {recentTenThreads.length === 0 ? (
                      <div className="py-6 px-2 text-center">
                        <p className="text-xs font-medium text-foreground">No recent conversations</p>
                        <p className="text-[11px] text-muted-foreground mt-0.5">
                          Click + above to start a research thread.
                        </p>
                      </div>
                    ) : (
                      recentTenThreads.map((t) => {
                        const isActive = t.id === activeThreadId
                        return (
                          <button
                            key={t.id}
                            type="button"
                            onClick={() => {
                              if (!isActive) navigate(`/chat/${t.id}`)
                              setRailRecentOpen(false)
                            }}
                            className={cn(
                              "group flex w-full items-center justify-between gap-1.5 rounded-lg px-2 py-1.5 text-left text-xs transition-colors cursor-pointer",
                              isActive
                                ? "bg-accent text-accent-foreground font-medium"
                                : "text-foreground hover:bg-muted/70 dark:hover:bg-[#2c2c2c]"
                            )}
                          >
                            <span className="truncate min-w-0 flex-1">{t.title || "Untitled Analysis"}</span>
                            <div className="flex items-center gap-1 shrink-0 ml-1">
                              <span className="text-[10px] text-muted-foreground font-mono">
                                {formatRelativeTime(t.updated_at || t.created_at)}
                              </span>
                            </div>
                          </button>
                        )
                      })
                    )}
                  </div>
                </div>
              </PopoverContent>
            </Popover>
          </div>
        </div>

        {/* Bottom User Avatar */}
        <div className="flex flex-col items-center gap-2">
          {archivedThreads.length > 0 && (
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Archived chats"
                  onClick={() => {
                    void handleRefreshArchived()
                    setShowArchivedDialog(true)
                  }}
                  className="text-muted-foreground hover:text-foreground cursor-pointer"
                >
                  <Archive className="size-4" />
                </Button>
              </TooltipTrigger>
              <TooltipContent side="right">
                Archived chats ({archivedThreads.length})
              </TooltipContent>
            </Tooltip>
          )}

          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-sm" className="rounded-lg p-0">
                <Avatar className="size-7">
                  <AvatarFallback className="text-[10px] bg-primary/10 text-primary">
                    {userInitials}
                  </AvatarFallback>
                </Avatar>
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent side="right" align="end" className="w-56">
              <DropdownMenuLabel className="font-normal">
                <div className="flex flex-col space-y-1">
                  <p className="text-xs font-semibold text-foreground truncate">
                    {user?.email}
                  </p>
                  <p className="text-[10px] text-muted-foreground">
                    Equity Research Analyst
                  </p>
                </div>
              </DropdownMenuLabel>
              <DropdownMenuSeparator />
              {deleteSetting}
              <DropdownMenuSeparator className="my-1 -mx-1 h-px bg-zinc-200 dark:bg-[#333333]" />
              <DropdownMenuItem
                onClick={() => void signOut()}
                className="text-destructive focus:text-destructive"
              >
                <LogOut className="mr-2 size-3.5" />
                <span>Sign out</span>
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </aside>
      ) : (
      <aside
        style={{ width: `${sidebarWidth}px` }}
        className={cn(
          "relative max-md:fixed max-md:inset-y-0 max-md:left-0 max-md:z-40 max-md:w-[min(320px,90vw)]! flex h-dvh shrink-0 flex-col justify-between border-r border-border/80 bg-sidebar select-none",
          isResizing ? "transition-none" : "transition-[width] duration-150"
        )}
      >
        {/* Draggable Resize Handle */}
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="Sidebar width"
          tabIndex={0}
          aria-valuemin={200}
          aria-valuemax={500}
          aria-valuenow={sidebarWidth}
          onKeyDown={(event) => {
            if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return
            event.preventDefault()
            const width = Math.max(200, Math.min(500, sidebarWidth + (event.key === "ArrowLeft" ? -10 : 10)))
            setSidebarWidth(width)
            localStorage.setItem("sidebar_width", String(width))
          }}
          onMouseDown={handleStartResize}
          onDoubleClick={handleResetResize}
          title="Drag to resize sidebar (double-click to reset)"
          className={cn(
            "group/resizer max-md:hidden absolute -right-1 top-0 z-30 h-full w-2 cursor-col-resize select-none",
            "after:absolute after:inset-y-0 after:left-1 after:w-0.5 after:transition-colors",
            isResizing
              ? "after:bg-primary"
              : "hover:after:bg-primary/50 after:bg-transparent"
          )}
        />

        {/* Top Workspace Header */}
        <div>
          <div className="flex h-14 items-center justify-between border-b border-border/80 pl-4 pr-3">
            {/* Prominent non-clickable logo with full emblem and name */}
            <div className="flex items-center shrink-0 select-none pointer-events-none">
              <img
                src="/meridian-logo-light.png"
                alt="Meridian Research"
                className="h-8.5 w-auto object-contain dark:hidden"
              />
              <img
                src="/meridian-logo-dark.png"
                alt="Meridian Research"
                className="h-8.5 w-auto object-contain hidden dark:block"
              />
            </div>

            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon-xs"
                  ref={toggleRef}
                  aria-expanded={!isCollapsed}
                  onClick={onToggleCollapse}
                  className="ml-auto shrink-0 text-muted-foreground hover:text-foreground cursor-pointer"
                >
                  <PanelLeftClose className="size-3.5" />
                  <span className="sr-only">Collapse sidebar (⌘B)</span>
                </Button>
              </TooltipTrigger>
              <TooltipContent side="right">Collapse sidebar (⌘B)</TooltipContent>
            </Tooltip>
          </div>

          {/* Action Controls: New Chat + Search */}
          <div className="p-3 space-y-2">
            <Button
              variant="outline"
              onClick={() => void handleNewChat()}
              className="w-full justify-start gap-2.5 rounded-xl border border-border/80 bg-card text-foreground shadow-2xs hover:bg-muted/70 hover:text-foreground cursor-pointer h-9 px-3 text-xs font-medium transition-colors"
            >
              <Plus className="size-4 text-muted-foreground" />
              <span>New Research Thread</span>
            </Button>

            {/* Thread Search Filter */}
            <div className="relative">
              <Search className="absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
              <input
                type="text"
                aria-label="Search conversations" placeholder="Search conversations..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="h-8 w-full rounded-xl border border-border/70 bg-card/60 pl-8 pr-3 text-xs text-foreground placeholder:text-muted-foreground/60 transition-colors focus:border-foreground/30 focus:bg-card focus:outline-none"
              />
              {searchQuery && (
                <button
                  type="button"
                  aria-label="Clear search" onClick={() => setSearchQuery("")}
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground cursor-pointer"
                >
                  <X className="size-3" />
                </button>
              )}
            </div>
          </div>
        </div>

        {/* Chronological + Pinned Thread List */}
        <ScrollArea className="flex-1 px-3 w-full min-w-0">
          {loading ? (
            <div className="space-y-2 py-4">
              <div className="h-8 animate-pulse rounded-lg bg-muted/60" />
              <div className="h-8 animate-pulse rounded-lg bg-muted/40" />
              <div className="h-8 animate-pulse rounded-lg bg-muted/20" />
            </div>
          ) : filteredThreads.length === 0 ? (
            <div className="py-8 text-center text-xs text-muted-foreground">
              {searchQuery ? "No matching conversations" : "No conversations yet"}
            </div>
          ) : (
            <div className="space-y-4 py-1">
              {/* Pinned Threads Group */}
              {pinnedThreads.length > 0 && (
                <div>
                  <div className="flex items-center gap-1.5 px-2 pb-1 text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">
                    <Pin className="size-2.5 fill-current opacity-70" />
                    <span>Pinned</span>
                  </div>
                  <div className="space-y-0.5">
                    {pinnedThreads.map(renderThreadItem)}
                  </div>
                </div>
              )}

              {/* Today Group */}
              {todayThreads.length > 0 && (
                <div>
                  <p className="px-2 pb-1 text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">
                    Today
                  </p>
                  <div className="space-y-0.5">
                    {todayThreads.map(renderThreadItem)}
                  </div>
                </div>
              )}

              {/* Previous 7 Days Group */}
              {weekThreads.length > 0 && (
                <div>
                  <p className="px-2 pb-1 text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">
                    Previous 7 Days
                  </p>
                  <div className="space-y-0.5">
                    {weekThreads.map(renderThreadItem)}
                  </div>
                </div>
              )}

              {/* Older Group */}
              {olderThreads.length > 0 && (
                <div>
                  <p className="px-2 pb-1 text-[10px] font-semibold tracking-wider text-muted-foreground uppercase">
                    Older Filings
                  </p>
                  <div className="space-y-0.5">
                    {olderThreads.map(renderThreadItem)}
                  </div>
                </div>
              )}
            </div>
          )}
        </ScrollArea>

        {/* Archived Conversations Link & User Footer */}
        <div className="border-t border-border/80 bg-sidebar p-3 space-y-2">
          {archivedThreads.length > 0 && (
            <button
              type="button"
              onClick={() => {
                void handleRefreshArchived()
                setShowArchivedDialog(true)
              }}
              className="flex w-full items-center justify-between rounded-xl border border-border/60 bg-card/40 px-2.5 py-1.5 text-xs text-muted-foreground transition-colors hover:bg-card hover:text-foreground cursor-pointer"
            >
              <div className="flex items-center gap-2">
                <FolderArchive className="size-3.5" />
                <span>Archived Chats</span>
              </div>
              <Badge variant="muted" className="h-4 px-1.5 font-mono text-[9px]">
                {archivedThreads.length}
              </Badge>
            </button>
          )}

          {/* Analyst Profile Dropdown */}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                className="flex w-full items-center justify-between rounded-xl border border-border/70 bg-card/70 p-2 text-left shadow-2xs transition-colors hover:bg-card hover:border-border cursor-pointer outline-none"
              >
                <div className="flex min-w-0 items-center gap-2.5">
                  <Avatar className="size-7">
                    <AvatarFallback className="text-[10px] bg-primary/10 text-primary">
                      {userInitials}
                    </AvatarFallback>
                  </Avatar>
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-xs font-semibold text-foreground">
                      {user?.email}
                    </p>
                    <p className="text-[10px] text-muted-foreground">
                      Equity Research Analyst
                    </p>
                  </div>
                </div>
                <MoreHorizontal className="size-3.5 text-muted-foreground" />
              </button>
            </DropdownMenuTrigger>

            <DropdownMenuContent
              side="top"
              align="center"
              sideOffset={8}
              className="w-56 mb-1 rounded-2xl border border-zinc-200 bg-white p-1.5 text-zinc-900 shadow-xl dark:border-[#333333] dark:bg-[#212121] dark:text-[#ececec] dark:shadow-2xl dark:shadow-black/80"
            >
              <DropdownMenuLabel>
                <span className="block text-xs font-semibold text-foreground truncate">
                  {user?.email}
                </span>
                <span className="block text-[10px] text-muted-foreground font-normal">
                  Internal Analyst Account
                </span>
              </DropdownMenuLabel>
              <DropdownMenuSeparator className="my-1 -mx-1 h-px bg-zinc-200 dark:bg-[#333333]" />
              {deleteSetting}
              <DropdownMenuItem
                onClick={() => void signOut()}
                className="cursor-pointer gap-2.5 rounded-xl px-2.5 py-2 text-xs font-medium text-red-600 hover:bg-red-500/10 dark:text-[#ef4444] dark:hover:bg-red-500/15 dark:hover:text-[#f87171]"
              >
                <LogOut className="size-3.5" />
                <span>Log out</span>
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </aside>
      )}

      <ArchivedChatsDialog
        showArchivedDialog={showArchivedDialog}
        setShowArchivedDialog={setShowArchivedDialog}
        loadingArchived={loadingArchived}
        archivedThreads={archivedThreads}
        handleToggleArchive={handleToggleArchive}
        handleRequestDelete={handleRequestDelete}
      />
      <DeleteChatDialog
        threadPendingDelete={threadPendingDelete}
        setThreadPendingDelete={setThreadPendingDelete}
        dontAskAgainDelete={dontAskAgainDelete}
        setDontAskAgainDelete={setDontAskAgainDelete}
        executeDelete={executeDelete}
      />
    </>
  )
}
