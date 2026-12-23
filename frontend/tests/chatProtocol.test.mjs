import assert from "node:assert/strict"
import test from "node:test"
import { readChatStream, createSubmission } from "../src/lib/chatProtocol.ts"

const bytes = text => new TextEncoder().encode(text)
const header = '2:[{"type":"user_message","messageId":"u"},{"type":"model_resolved","messageId":"a","actualModel":"gemini","requestedModel":"gemini","wasSwitched":false,"groundingFailed":false}]\n'
const text = '0:"€ café 📈"\n'
const stop = 'd:{"finishReason":"stop"}\n'
const valid = header + text + stop

function collect(...chunks) {
  const stream = new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(chunk)
      controller.close()
    }
  })
  return Array.fromAsync(readChatStream(stream, new AbortController().signal))
}

test("every byte boundary including split UTF-8", async () => {
  const data = bytes(valid)
  for (let i = 0; i <= data.length; i++) {
    const events = await collect(data.slice(0, i), data.slice(i))
    assert.deepEqual(events.map(e => e.type ?? e), ["user_message", "model_resolved", "€ café 📈"])
  }
})

test("bad records, conflicting IDs and missing or duplicate terminal events", async () => {
  for (const body of [
    header + text, valid.trimEnd(), valid + stop, valid + text, header + stop,
    text + stop, header + '0:" "\n' + stop, valid.replace(text, '0:null\n'),
    header + '2:[{"type":"citations","messageId":"b","citations":[]}]\n' + text + stop,
    header + '2:[{"type":"status"}]\n' + text + stop, '2:bad\n' + valid,
    valid + "partial", valid.replace("stop", "error"), 'x:{}\n' + valid,
  ]) await assert.rejects(collect(bytes(body)))
  await assert.rejects(collect(bytes(valid), Uint8Array.of(0xe2)))
})

test("server error wins and a fresh retry starts with clean parser state", async () => {
  await assert.rejects(collect(bytes('3:"Quota exceeded"\nd:{"finishReason":"error"}\n')), /Quota exceeded/)
  await assert.rejects(collect(bytes(header + text)))
  assert.equal((await collect(bytes(valid))).at(-1), "€ café 📈")
})

test("abort cancels a pending read and releases the reader", async () => {
  const controller = new AbortController()
  let cancelled = false
  const body = new ReadableStream({ cancel() { cancelled = true } })
  const result = readChatStream(body, controller.signal).next()
  controller.abort()
  await assert.rejects(result, { name: "AbortError" })
  assert.ok(cancelled && !body.locked)
})

test("retries preserve request and target IDs while new submissions get distinct IDs", () => {
  for (const options of [{}, { editMessageId: "edit" }, { parentUserMessageId: "parent" }]) {
    const first = createSubmission("question", "chosen-model", options)
    const retry = createSubmission(first.content, first.model, first.options)
    assert.deepEqual(retry, first)
    assert.notEqual(createSubmission(first.content, first.model, options).options.requestId, first.options.requestId)
  }
})
