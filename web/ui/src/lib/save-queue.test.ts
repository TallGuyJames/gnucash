import { expect, it } from 'vitest'

import { SaveQueue } from './save-queue'

const settle = () => new Promise((done) => setTimeout(done, 0))

/** A server that answers only when told to. */
function setup() {
  const queue = new SaveQueue<string, object>((a, b) => ({ ...a, ...b }))
  const sent: { body: object; answer: () => void; fail: (e: Error) => void }[] = []
  queue.send = (batch) => new Promise<void>((answer, fail) => sent.push({ body: Object.fromEntries(batch), answer, fail }))
  return { queue, sent }
}

it('sends one request at a time and joins what changed meanwhile', async () => {
  const { queue, sent } = setup()
  queue.put([['a', { x: 1 }]])
  queue.put([['a', { x: 2 }]])
  queue.put([['a', { y: 3 }], ['b', { x: 4 }]])
  expect(sent.map((s) => s.body)).toEqual([{ a: { x: 1 } }])
  expect(Object.fromEntries(queue.pending)).toEqual({ a: { x: 2, y: 3 }, b: { x: 4 } })
  sent[0]!.answer()
  await settle()
  expect(sent[1]!.body).toEqual({ a: { x: 2, y: 3 }, b: { x: 4 } })
  sent[1]!.answer()
  await settle()
  expect([queue.idle, sent.length]).toEqual([true, 2])
})

it('keeps everything after a failure, newest value first, and sends it on retry', async () => {
  const { queue, sent } = setup()
  queue.put([['a', { x: 1, y: 1 }]])
  queue.put([['a', { x: 2 }]])
  sent[0]!.fail(new Error('offline'))
  await settle()
  expect([queue.error, queue.busy, queue.idle]).toEqual([new Error('offline'), false, false])
  expect(sent.length).toBe(1)
  queue.retry()
  expect(sent[1]!.body).toEqual({ a: { x: 2, y: 1 } })
  expect(queue.error).toBeNull()
  sent[1]!.answer()
  await settle()
  expect(queue.idle).toBe(true)
})

it('can throw unsaved changes away', async () => {
  const { queue, sent } = setup()
  queue.put([['a', {}]])
  sent[0]!.fail(new Error('stale'))
  await settle()
  queue.drop()
  expect([queue.error, queue.idle]).toEqual([null, true])
})
