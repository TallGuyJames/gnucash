import { useRef, useSyncExternalStore } from 'react'

const BASE = '/api/v1'

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly field: string | null = null,
  ) {
    super(message)
    this.name = 'ApiError'
  }

  /** The write may or may not have landed: the answer never arrived. */
  get unconfirmed() {
    return this.code === 'network' || (this.status >= 502 && this.status <= 504)
  }

  /** Our own server said something about it, so show its words. Otherwise only the page can explain. */
  get explained() {
    return this.code !== 'network' && this.code !== 'unexpected'
  }
}

export const isStale = (error: unknown): boolean => error instanceof ApiError && error.code === 'stale'

export const messageOf = (error: unknown): string =>
  error instanceof Error ? error.message : 'Something went wrong. Try again.'

let signedOut = false
const watchers = new Set<() => void>()
function setSignedOut(value: boolean) {
  if (value === signedOut) return
  signedOut = value
  watchers.forEach((run) => run())
}
const watch = (run: () => void) => {
  watchers.add(run)
  return () => void watchers.delete(run)
}
/** True from the first request that was sent to the sign-in page until one gets through again. */
export const useSignedOut = () => useSyncExternalStore(watch, () => signedOut)

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
type Params = Record<string, string | boolean | null | undefined>

/** Address of a file to open in a new tab. To save one, use DownloadButton. */
export function downloadUrl(path: string, params: Params): string {
  return `${BASE}${path}${queryOf(params)}`
}

function queryOf(params: Params = {}): string {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== '') query.set(key, `${value}`)
  }
  return query.size ? `?${query}` : ''
}

type Options = { params?: Params; body?: unknown }

/** A body that is a file goes out as it is; anything else as JSON. */
export async function api<T>(method: Method, path: string, options: Options = {}): Promise<T> {
  const response = await send(method, path, options)
  if (response.status === 204) return undefined as T
  const data: unknown = await response.json().catch(() => null)
  if (data === null) throw unreadable(response)
  return data as T
}

/** Fetch a file, so that a refusal can be shown here instead of being saved as the file. */
export async function download(path: string, params: Params = {}): Promise<{ file: Blob; name: string }> {
  const response = await send('GET', path, { params })
  const name = /filename="?([^";]+)/.exec(response.headers.get('Content-Disposition') ?? '')?.[1] ?? ''
  const file = await response.blob().catch(() => {
    throw new ApiError(0, 'network', 'The download was cut off. Try again.')
  })
  return { file, name }
}

const unreadable = (response: Response) =>
  new ApiError(response.status, 'unexpected', 'The server sent an answer this page could not read. Try again.')

async function send(method: Method, path: string, options: Options): Promise<Response> {
  const search = queryOf(options.params)
  const file = options.body instanceof Blob ? options.body : null

  let response: Response
  try {
    response = await fetch(`${BASE}${path}${search}`, {
      method,
      headers: options.body === undefined ? undefined : { 'Content-Type': file ? 'application/octet-stream' : 'application/json' },
      body: file ?? (options.body === undefined ? undefined : JSON.stringify(options.body)),
      credentials: 'same-origin',
      // A redirect here is always the sign-in page, which a fetch cannot follow.
      redirect: 'manual',
    })
  } catch {
    throw new ApiError(0, 'network', 'Could not reach the server. Check your connection and try again.')
  }

  if (response.type === 'opaqueredirect' || response.status === 401) {
    setSignedOut(true)
    throw new ApiError(401, 'signed_out', 'You have been signed out. Sign in again in another tab, then come back and try again.')
  }
  setSignedOut(false)
  if (response.ok) return response

  const data: unknown = await response.json().catch(() => null)
  const error = (data as { error?: { code?: string; message?: string; field?: string | null } } | null)?.error
  if (!error?.message) throw unreadable(response)
  throw new ApiError(response.status, error.code ?? 'unexpected', error.message, error.field ?? null)
}

/**
 * One id per distinct payload. Sending the same thing again after a lost answer reuses
 * the id, so the server returns the first result and nothing is entered twice.
 */
export function useRequestId() {
  const last = useRef<{ key: string; id: string } | null>(null)
  return {
    idFor(payload: unknown): string {
      const key = JSON.stringify(payload)
      if (last.current?.key !== key) last.current = { key, id: crypto.randomUUID() }
      return last.current.id
    },
    /** Call after success, so that entering the same thing again on purpose works. */
    done() {
      last.current = null
    },
  }
}
