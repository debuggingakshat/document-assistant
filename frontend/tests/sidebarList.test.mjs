import assert from "node:assert/strict"
import test from "node:test"
import { sidebarList } from "../src/lib/sidebarList.ts"
import { filterThreads, groupThreads } from "../src/lib/threadList.ts"

const chat = { id: "a", title: "Original", is_archived: false }
const archived = { ...chat, is_archived: true }
const other = { ...chat, id: "b" }

function panel(isArchived = false) {
  let rows = []
  const finishes = []
  const list = sidebarList(isArchived, update => { rows = update(rows) })
  function read() {
    const deferred = Promise.withResolvers()
    const done = list.refresh(() => deferred.promise, failed => finishes.push(failed))
    return {
      async returnRows(snapshot) {
        deferred.resolve(snapshot)
        await done
      },
      async fail() {
        deferred.reject(new Error("offline"))
        await done
      },
    }
  }
  return { list, read, finishes, rows: () => rows }
}

test("reopening archives ignores the older snapshot and its loading callback", async () => {
  const archive = panel(true)
  await archive.read().returnRows([archived])
  const older = archive.read()
  const latest = archive.read()
  await latest.returnRows([])
  await older.returnRows([archived])
  assert.deepEqual(archive.rows(), [])
  assert.deepEqual(archive.finishes, [false, false])
})

test("archive, restore and deletion survive delayed snapshots in both lists", async () => {
  const active = panel()
  const archive = panel(true)
  for (const change of [archived, chat, undefined]) {
    const a = active.read()
    const b = archive.read()
    active.list.replace(chat.id, change)
    archive.list.replace(chat.id, change)
    await b.returnRows([archived])
    await a.returnRows([chat, other])
    assert.deepEqual(active.rows(), change === chat ? [chat, other] : [other])
    assert.deepEqual(archive.rows(), change === archived ? [archived] : [])
  }
})

test("creation, pin and generated title survive first load and remain searchable", async () => {
  const active = panel()
  const load = active.read()
  active.list.replace(chat.id, chat)
  const pinned = { ...chat, title: "Renamed", is_pinned: true }
  active.list.replace(chat.id, pinned)
  active.list.rename(other.id, "Generated")
  await load.returnRows([chat, other])
  assert.deepEqual(groupThreads(filterThreads(active.rows(), " RENAME ")).pinnedThreads, [pinned])
  assert.deepEqual(filterThreads(active.rows(), "generated"), [{ ...other, title: "Generated" }])
  await active.read().returnRows([other])
  assert.deepEqual(active.rows(), [other])
})

test("stale failures cannot finish newer reads and failed refresh keeps visible data", async () => {
  const active = panel()
  active.list.replace(chat.id, chat)
  const old = active.read()
  const current = active.read()
  await old.fail()
  assert.deepEqual(active.finishes, [])
  await current.fail()
  assert.deepEqual(active.finishes, [true])
  assert.deepEqual(active.rows(), [chat])
})

test("account cleanup invalidates pending reads even across a remount", async () => {
  const active = panel()
  const old = active.read()
  active.list.cancel()
  await old.returnRows([chat])
  assert.deepEqual(active.rows(), [])
  assert.deepEqual(active.finishes, [])
  await active.read().returnRows([other])
  assert.deepEqual(active.rows(), [other])
})
