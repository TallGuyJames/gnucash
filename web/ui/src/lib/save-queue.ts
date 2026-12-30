import { useEffect, useState, useSyncExternalStore } from 'react'

/**
 * Saves small changes as they are made, one request at a time. What is changed during a
 * request goes out together in the next one, so fast work is never blocked or reordered.
 * After a failure everything unsaved is kept, and `retry` or the next change sends it.
 */
export class SaveQueue<K, V> {
  send: (batch: Map<K, V>) => Promise<unknown> = async () => {}
  error: unknown = null
  private waiting = new Map<K, V>()
  private sending = new Map<K, V>()
  private revision = 0
  private listeners = new Set<() => void>()

  constructor(private merge: (older: V, newer: V) => V = (_older, newer) => newer) {}

  /** Everything that the server has not confirmed yet. */
  get pending(): Map<K, V> {
    return this.join(this.sending, this.waiting)
  }
  get busy() {
    return this.sending.size > 0
  }
  get idle() {
    return !this.sending.size && !this.waiting.size
  }

  put(changes: Iterable<[K, V]>) {
    this.waiting = this.join(this.waiting, new Map(changes))
    void this.run()
  }
  retry = () => void this.run()
  drop = () => {
    this.waiting = new Map()
    this.error = null
    this.changed()
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => void this.listeners.delete(listener)
  }
  snapshot = () => this.revision

  private async run() {
    this.error = null
    this.changed()
    if (this.sending.size) return
    while (this.waiting.size) {
      this.sending = this.waiting
      this.waiting = new Map()
      try {
        await this.send(this.sending)
        this.sending = new Map()
      } catch (error) {
        this.waiting = this.join(this.sending, this.waiting)
        this.sending = new Map()
        this.error = error
        return this.changed()
      }
      this.changed()
    }
  }

  private join(older: Map<K, V>, newer: Map<K, V>): Map<K, V> {
    const all = new Map(older)
    for (const [key, value] of newer) all.set(key, all.has(key) ? this.merge(all.get(key)!, value) : value)
    return all
  }

  private changed() {
    this.revision++
    this.listeners.forEach((run) => run())
  }
}

export function useSaveQueue<K, V>(send: (batch: Map<K, V>) => Promise<unknown>, merge?: (older: V, newer: V) => V): SaveQueue<K, V> {
  const [queue] = useState(() => new SaveQueue<K, V>(merge))
  queue.send = send
  useSyncExternalStore(queue.subscribe, queue.snapshot)
  const { idle } = queue
  useEffect(() => {
    if (idle) return
    const warn = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [idle])
  return queue
}
