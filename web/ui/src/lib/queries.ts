import {
  QueryClient, useInfiniteQuery, useMutation, useQuery, useQueryClient, type UseMutationOptions,
} from '@tanstack/react-query'
import { useCallback, useMemo, useRef } from 'react'

import { api, ApiError } from './api'
import type {
  Account, AuditEntry, Book, BookSettings, Chart, Currency, Dashboard, Me, Page, RegisterRow, Report, Transaction, User,
} from './types'

export const createQueryClient = () =>
  new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 10_000,
        retry: (count, error) => count < 2 && error instanceof ApiError && error.unconfirmed,
      },
    },
  })

export const useMe = () =>
  useQuery({
    queryKey: ['me'],
    queryFn: () => api<Me>('GET', '/me'),
    // Without a currency the engine was not ready yet, so ask again soon.
    staleTime: (q) => (q.state.data?.currency ? 300_000 : 0),
  })

const NONE: Account[] = []

/** Every account, plus a lookup by id. The picker and all labels read from here. */
export function useAccounts() {
  const query = useQuery({ queryKey: ['accounts'], queryFn: () => fetchAll<Account>('/accounts') })
  const list = query.data ?? NONE
  const byId = useMemo(() => new Map(list.map((a) => [a.id, a])), [list])
  return { ...query, list, byId }
}

export async function fetchAll<T>(path: string, params: Record<string, string> = {}): Promise<T[]> {
  const items: T[] = []
  let cursor: string | null = null
  do {
    const page: Page<T> = await api<Page<T>>('GET', path, { params: { ...params, cursor } })
    items.push(...page.items)
    cursor = page.next_cursor
  } while (cursor)
  return items
}

/** A list that grows with "Show more". `items` is every page loaded so far. */
export function usePaged<T>(key: readonly unknown[], path: string, params: Record<string, string | undefined> = {}, enabled = true) {
  const query = useInfiniteQuery({
    queryKey: [...key, params],
    queryFn: ({ pageParam }) => api<Page<T>>('GET', path, { params: { ...params, cursor: pageParam } }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
    enabled,
  })
  const items = useMemo(() => query.data?.pages.flatMap((p) => p.items) ?? [], [query.data])
  return { ...query, items }
}

type Range = { date_from?: string; date_to?: string }

/** Newest first. */
export const useRegister = (accountId: string, range: Range = {}) =>
  usePaged<RegisterRow>(['register', accountId], `/accounts/${accountId}/register`, { ...range, limit: '100' })

export const useSearch = (filters: Range & { text?: string; account_id?: string; amount_min?: string; amount_max?: string }, limit = '50', enabled = true) =>
  usePaged<Transaction>(['search'], '/search', { ...filters, limit }, enabled)

export const fetchTransaction = (id: string) => api<Transaction>('GET', `/transactions/${id}`)
export const useTransaction = (id: string) =>
  useQuery({ queryKey: ['transaction', id], queryFn: () => fetchTransaction(id) })

/** Null when this server has no dashboard figures. */
export const useDashboard = () =>
  useQuery({
    queryKey: ['dashboard'],
    queryFn: () =>
      api<Dashboard>('GET', '/dashboard').catch((error: unknown) => {
        if (error instanceof ApiError && error.status === 404) return null
        throw error
      }),
  })
export const useUsers = () => useQuery({ queryKey: ['users'], queryFn: () => fetchAll<User>('/users') })
export const useAudit = (filters: Range & { email?: string; op?: string; object_id?: string }) =>
  usePaged<AuditEntry>(['audit'], '/audit', { ...filters, limit: '100' })

export const useBook = () => useQuery({ queryKey: ['book'], queryFn: () => api<Book>('GET', '/book') })
export const useCurrencies = () =>
  useQuery({ queryKey: ['currencies'], queryFn: () => fetchAll<Currency>('/currencies'), staleTime: Infinity })
export const fetchSettings = () => api<BookSettings>('GET', '/settings')
export const useSettings = () => useQuery({ queryKey: ['settings'], queryFn: fetchSettings })
export const useCharts = () => useQuery({ queryKey: ['charts'], queryFn: () => fetchAll<Chart>('/setup/charts'), staleTime: Infinity })
export const useReports = () => useQuery({ queryKey: ['reports'], queryFn: () => fetchAll<Report>('/reports'), staleTime: 300_000 })

/**
 * Any write. One posting can move balances, registers, totals and the log, so every
 * query except the signed-in person is refreshed. A lost answer refreshes too: the
 * write may have landed. The same write again while it is still on its way is ignored:
 * the second click of a double click would clash with the first.
 */
export function useWrite<TResult, TInput>(
  run: (input: TInput) => Promise<TResult>,
  options: Omit<UseMutationOptions<TResult, Error, TInput>, 'mutationFn' | 'onSettled'> = {},
) {
  const client = useQueryClient()
  const sending = useRef(new Set<string>())
  const write = useMutation({
    ...options,
    mutationFn: run,
    onSettled: (_result, error, input) => {
      sending.current.delete(JSON.stringify(input))
      if (!error || (error instanceof ApiError && error.unconfirmed)) {
        void client.invalidateQueries({ predicate: (q) => q.queryKey[0] !== 'me' })
      }
    },
  })
  const { mutate } = write
  const once = useCallback((input: TInput) => {
    // The button is only disabled at the next render, which can be too late.
    const key = JSON.stringify(input)
    if (sending.current.has(key)) return
    sending.current.add(key)
    mutate(input)
  }, [mutate])
  return { ...write, mutate: once }
}
