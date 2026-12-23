import { useCallback, useEffect, useState, useSyncExternalStore } from "react"
import { Outlet, useLocation, useParams } from "react-router-dom"
import { Sidebar } from "@/components/chat/Sidebar"

const narrow = window.matchMedia("(max-width: 767px)")
function subscribe(listener: () => void) {
  narrow.addEventListener("change", listener)
  return () => narrow.removeEventListener("change", listener)
}

export function ChatLayout() {
  const { threadId } = useParams()
  const { key } = useLocation()
  const mobile = useSyncExternalStore(subscribe, () => narrow.matches)
  const [openAt, setOpenAt] = useState<string | null>(null)
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem("sidebar_collapsed") === "true")
  const drawer = mobile && openAt === key
  const toggleSidebar = useCallback(() => {
    if (mobile) setOpenAt((previous) => previous === key ? null : key)
    else setCollapsed((previous) => !previous)
  }, [mobile, key])

  useEffect(() => {
    localStorage.setItem("sidebar_collapsed", String(collapsed))
  }, [collapsed])

  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.defaultPrevented || e.repeat || e.isComposing) return
      if (drawer && e.key === "Escape") setOpenAt(null)
      if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "b") {
        e.preventDefault()
        toggleSidebar()
      }
    }
    window.addEventListener("keydown", handleKeyDown)
    return () => window.removeEventListener("keydown", handleKeyDown)
  }, [drawer, toggleSidebar])

  return (
    <div className="flex h-dvh w-full overflow-hidden bg-background">
      {drawer && <button aria-label="Close sidebar" className="fixed inset-0 z-30 bg-black/40" onClick={toggleSidebar} />}
      <Sidebar
        activeThreadId={threadId}
        isCollapsed={mobile ? !drawer : collapsed}
        onToggleCollapse={toggleSidebar}
        onSelectThread={drawer ? toggleSidebar : undefined}
      />
      <main inert={drawer} className="flex min-w-0 flex-1 overflow-hidden">
        <Outlet />
      </main>
    </div>
  )
}
