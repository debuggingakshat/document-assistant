import { useEffect, useMemo, useState } from "react"
import { listThreads, type Thread } from "@/lib/api"
import { sidebarList } from "@/lib/sidebarList"
import { byActivity } from "@/lib/threadList"

export function useSidebarThreads() {
  const [activeRows, setThreads] = useState<Thread[]>([])
  const [archivedThreads, setArchivedThreads] = useState<Thread[]>([])
  const [loading, setLoading] = useState(true)
  const [loadingArchived, setLoadingArchived] = useState(false)
  const [active] = useState(() => sidebarList(false, setThreads))
  const [archive] = useState(() => sidebarList(true, setArchivedThreads))
  const threads = useMemo(() => [...activeRows].sort(byActivity), [activeRows])

  useEffect(() => {
    function refreshActive() {
      void active.refresh(() => listThreads(false), () => setLoading(false))
    }
    function finished(e: Event) {
      if ((e as CustomEvent<{ threadId?: string }>).detail?.threadId) refreshActive()
    }
    function created(e: Event) {
      const row = (e as CustomEvent<Thread>).detail
      if (row?.id) active.replace(row.id, row)
    }
    function renamed(e: Event) {
      const detail = (e as CustomEvent<{ threadId: string; title: string }>).detail
      if (!detail) return
      active.rename(detail.threadId, detail.title)
      archive.rename(detail.threadId, detail.title)
    }

    refreshActive()
    void archive.refresh(() => listThreads(true), () => {})
    window.addEventListener("thread_title_updated", renamed)
    window.addEventListener("meridian_stream_finished", finished)
    window.addEventListener("meridian_thread_created", created)
    return () => {
      active.cancel()
      archive.cancel()
      window.removeEventListener("thread_title_updated", renamed)
      window.removeEventListener("meridian_stream_finished", finished)
      window.removeEventListener("meridian_thread_created", created)
    }
  }, [active, archive])

  function handleRefreshArchived() {
    setLoadingArchived(true)
    return archive.refresh(() => listThreads(true), failed => {
      setLoadingArchived(false)
      if (failed) window.alert("Could not refresh archived chats.")
    })
  }

  function replaceThread(id: string, row?: Thread) {
    active.replace(id, row)
    archive.replace(id, row)
  }

  return { threads, archivedThreads, loading, loadingArchived, handleRefreshArchived, replaceThread }
}
