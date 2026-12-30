import { api, isStale } from './api'
import { equal } from './money'

// Kept as exact numbers by the server, which may write them with more or fewer places.
const NUMBERS = new Set(['value', 'amount', 'quantity', 'price', 'discount', 'credit_limit'])

/** Does the saved record say everything that was sent? What was not sent does not count. */
export function holds(saved: unknown, sent: unknown, key = ''): boolean {
  if (sent === undefined) return true
  if (Array.isArray(sent)) {
    if (!Array.isArray(saved) || saved.length !== sent.length) return false
    const left = [...(saved as unknown[])]
    return sent.every((item) => {
      const at = left.findIndex((other) => holds(other, item))
      if (at >= 0) left.splice(at, 1)
      return at >= 0
    })
  }
  if (sent !== null && typeof sent === 'object') {
    if (saved === null || typeof saved !== 'object') return false
    return Object.entries(sent).every(([k, v]) => holds((saved as Record<string, unknown>)[k], v, k))
  }
  if (NUMBERS.has(key) && typeof sent === 'string' && typeof saved === 'string') return equal(saved, sent)
  return saved === sent
}

/**
 * Save a change to a record. If the server says the record is newer, look at it first: when it
 * already holds what was sent, an earlier try did land and only its answer was lost. Then it is
 * saved, and nobody else changed anything. `extra` goes along but is not part of the record.
 */
export async function patch<T>(path: string, version: string, sent: Record<string, unknown>, extra: Record<string, unknown> = {}): Promise<T> {
  try {
    return await api<T>('PATCH', path, { body: { ...sent, ...extra, version } })
  } catch (error) {
    if (!isStale(error)) throw error
    const now = await api<T>('GET', path).catch(() => null)
    if (now !== null && holds(now, sent)) return now
    throw error
  }
}
