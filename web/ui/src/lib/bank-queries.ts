import { useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'

import { api, ApiError } from './api'
import type { ImportDraft, ImportListed, OpenReconcile, PastReconciles, ReconcileView } from './bank'
import { usePaged } from './queries'
import type { Page } from './types'

const orNull = (error: unknown) => {
  if (error instanceof ApiError && error.status === 404) return null
  throw error
}

/** Store an answer to a write. An older read still on its way must not put the old state back. */
async function store<T>(client: QueryClient, key: readonly unknown[], value: T) {
  await client.cancelQueries({ queryKey: key })
  client.setQueryData(key, value)
}

export const useOpenReconciles = () =>
  useQuery({ queryKey: ['reconcile', 'open'], queryFn: async () => (await api<Page<OpenReconcile>>('GET', '/reconciliations/open')).items })

/** Null when no statement is being reconciled. */
export const useReconcile = (accountId: string) =>
  useQuery({
    queryKey: ['reconcile', accountId],
    queryFn: () => api<ReconcileView>('GET', `/accounts/${accountId}/reconcile`).catch(orNull),
    // Always look: another person may be ticking too.
    staleTime: 0,
  })
export function useStoreReconcile(accountId: string) {
  const client = useQueryClient()
  return (view: ReconcileView | null) => store(client, ['reconcile', accountId], view)
}

export const usePastReconciles = (accountId: string) =>
  useQuery({ queryKey: ['reconciliations', accountId], queryFn: () => api<PastReconciles>('GET', `/accounts/${accountId}/reconciliations`) })

export const useImports = (status: 'open' | 'done') => usePaged<ImportListed>(['imports'], '/imports', { status, limit: '20' })

export const fetchImport = (id: string) => api<ImportDraft>('GET', `/imports/${id}`)
export const useImport = (id: string) =>
  // Up to 5,000 rows, and every save returns them, so do not fetch them again on each focus.
  useQuery({ queryKey: ['import', id], queryFn: () => fetchImport(id), refetchOnWindowFocus: false })
export function useStoreImport(id: string) {
  const client = useQueryClient()
  return {
    current: () => client.getQueryData<ImportDraft>(['import', id]),
    store: (draft: ImportDraft) => store(client, ['import', id], draft),
  }
}
