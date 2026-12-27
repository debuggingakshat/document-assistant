import type { Thread } from "@/lib/api"

type Change = (rows: Thread[]) => Thread[]

// Replay only edits made while the current snapshot was in flight. A title
// event can arrive even before its row is visible on the first load.
export function sidebarList(archived: boolean, publish: (update: Change) => void) {
  let pending: Change[] | undefined

  function change(update: Change) {
    pending?.push(update)
    publish(update)
  }

  return {
    async refresh(read: () => Promise<Thread[]>, finish: (failed: boolean) => void) {
      const changes: Change[] = []
      pending = changes
      let rows: Thread[]
      try {
        rows = await read()
      } catch {
        if (pending !== changes) return
        pending = undefined
        finish(true)
        return
      }
      if (pending !== changes) return
      pending = undefined
      const result = changes.reduce((list, apply) => apply(list), rows)
      publish(() => result)
      finish(false)
    },
    cancel() {
      pending = undefined
    },
    replace(id: string, thread?: Thread) {
      change(rows => {
        const rest = rows.filter(row => row.id !== id)
        return thread && Boolean(thread.is_archived) === archived ? [thread, ...rest] : rest
      })
    },
    rename(id: string, title: string) {
      change(rows => rows.map(row => row.id === id ? { ...row, title } : row))
    },
  }
}
