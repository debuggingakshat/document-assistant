import type { Thread } from "@/lib/api"

export function byActivity(a: Thread, b: Thread) {
  return Number(Boolean(b.is_pinned)) - Number(Boolean(a.is_pinned))
    || Date.parse(b.updated_at) - Date.parse(a.updated_at)
    || a.id.localeCompare(b.id)
}

export function filterThreads(threads: Thread[], query: string) {
  const q = query.trim().toLowerCase()
  if (!q) return threads
  return threads.filter(t => (t.title || "Untitled Analysis").toLowerCase().includes(q))
}

export function groupThreads(filteredThreads: Thread[]) {
  const now = new Date()
  const pinned: Thread[] = []
  const today: Thread[] = []
  const week: Thread[] = []
  const older: Thread[] = []

  for (const t of filteredThreads) {
    if (t.is_pinned) {
      pinned.push(t)
      continue
    }

    const d = new Date(t.updated_at || t.created_at)
    const diffMs = now.getTime() - d.getTime()
    const diffDays = diffMs / (1000 * 60 * 60 * 24)

    if (diffDays < 1 && d.getDate() === now.getDate()) {
      today.push(t)
    } else if (diffDays < 7) {
      week.push(t)
    } else {
      older.push(t)
    }
  }

  return {
    pinnedThreads: pinned,
    todayThreads: today,
    weekThreads: week,
    olderThreads: older,
  }
}
