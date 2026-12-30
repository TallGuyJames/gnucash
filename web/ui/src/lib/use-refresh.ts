import { useQueryClient } from '@tanstack/react-query'

import { ApiError, isStale, messageOf } from './api'

const isGone = (error: unknown) => error instanceof ApiError && error.code === 'not_found'

/**
 * For writes from a list, which have no form to keep. When somebody else changed or removed
 * the row first, load the lists again, so that the next try uses the row as it is now.
 */
export function useRefreshWhenOutdated() {
  const client = useQueryClient()
  return (error: unknown) => {
    if (isStale(error) || isGone(error)) void client.invalidateQueries({ predicate: (q) => q.queryKey[0] !== 'me' })
  }
}

export function outdatedMessage(error: unknown): string | undefined {
  if (!error) return undefined
  if (isStale(error)) return 'Someone else changed this first. Close this, check it, and try again.'
  if (isGone(error)) return 'This is no longer here. Someone else changed or deleted it first.'
  return messageOf(error)
}
