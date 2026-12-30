import { QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, createRouter, RouterProvider } from '@tanstack/react-router'
import { render } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { vi } from 'vitest'

import { routeTree } from '@/app/routes'
import { createQueryClient } from '@/lib/queries'
import type { Account, Me, RegisterRow, Role, Transaction } from '@/lib/types'

export type Call = { method: string; path: string; params: URLSearchParams; body: Record<string, unknown> }
type Reply = unknown | ((call: Call) => unknown)

/** Return this from a handler to answer with an error, in the API's own shape. */
export class Refuse {
  constructor(readonly status: number, readonly code: string, readonly message: string, readonly field: string | null = null) {}
}
/** Return this to act as if the answer never arrived. */
export const LOST = Symbol('lost')

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const guid = (n: number) => n.toString(16).padStart(32, '0')

export const account = (n: number, name: string, type: Account['type'], extra: Partial<Account> = {}): Account => ({
  id: guid(n), name, full_name: name, code: '', description: '', type, parent_id: null, currency: 'USD', placeholder: false,
  hidden: false, balance: '0.00', reconciled_balance: '0.00', total_balance: '0.00', version: `a${n}`, ...extra,
})

export const CHECKING = account(1, 'Checking', 'BANK', { full_name: 'Assets:Checking', balance: '900.00', reconciled_balance: '500.00' })
export const SALES = account(2, 'Sales', 'INCOME', { full_name: 'Income:Sales', balance: '-1000.00' })
export const EXPENSES = account(3, 'Expenses', 'EXPENSE', { placeholder: true, total_balance: '100.00' })
export const SUPPLIES = account(4, 'Office supplies', 'EXPENSE', { full_name: 'Expenses:Office supplies', parent_id: guid(3), code: '6100', balance: '100.00' })
export const RENT = account(5, 'Rent', 'EXPENSE', { full_name: 'Expenses:Rent', parent_id: guid(3) })
export const EUROS = account(6, 'Euro account', 'BANK', { full_name: 'Assets:Euro account', currency: 'EUR' })
export const OWED = account(7, 'Accounts receivable', 'RECEIVABLE', { full_name: 'Assets:Accounts receivable' })
export const ACCOUNTS = [CHECKING, SALES, EXPENSES, SUPPLIES, RENT, EUROS, OWED]

export const PAPER: Transaction = {
  id: guid(100), date: '2026-03-02', num: '1001', description: 'Paper and toner', notes: '', currency: 'USD', void: false,
  void_reason: null, version: 'v1',
  splits: [
    { id: guid(101), account_id: SUPPLIES.id, account_name: SUPPLIES.full_name, memo: '', action: '', value: '100.00', amount: '100.00', reconcile: 'n' },
    { id: guid(102), account_id: CHECKING.id, account_name: CHECKING.full_name, memo: '', action: '', value: '-100.00', amount: '-100.00', reconcile: 'n' },
  ],
}

export const rowOf = (t: Transaction): RegisterRow => ({
  transaction: t, split_id: t.splits[1]!.id, amount: t.splits[1]!.amount, running_balance: '900.00', transfer_label: t.splits[0]!.account_name,
})

/**
 * The whole app against a pretend server. Keys are "GET /accounts"; a request nobody
 * expected gets a 404, as it would from the real one. Returns every write that was sent.
 */
export function renderApp(path: string, options: { role?: Role; me?: Partial<Me>; replies?: Record<string, Reply> } = {}) {
  const me: Me = { email: 'pat@example.com', role: options.role ?? 'editor', instance_name: 'Example Trading', accent: '#1f5a49', currency: 'USD', ...options.me }
  const replies: Record<string, Reply> = {
    'GET /me': me,
    'GET /accounts': { items: ACCOUNTS, next_cursor: null },
    [`GET /accounts/${CHECKING.id}/register`]: { items: [rowOf(PAPER)], next_cursor: null },
    'GET /attachments': { items: [], next_cursor: null },
    'GET /search': { items: [PAPER], next_cursor: null },
    [`GET /transactions/${PAPER.id}`]: PAPER,
    ...options.replies,
  }
  const calls: Call[] = []
  vi.stubGlobal('fetch', async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, 'http://localhost')
    const call: Call = {
      method: init.method ?? 'GET', path: url.pathname.replace('/api/v1', ''), params: url.searchParams,
      body: init.body instanceof Blob ? { file: init.body } : init.body ? JSON.parse(init.body as string) : {},
    }
    calls.push(call)
    const reply = replies[`${call.method} ${call.path}`]
    const result = typeof reply === 'function' ? await reply(call) : reply
    if (result === LOST) throw new TypeError('Failed to fetch')
    if (result === undefined) return json({ error: { code: 'not_found', message: 'There is nothing at this address.', field: null } }, 404)
    if (result instanceof Refuse) return json({ error: { code: result.code, message: result.message, field: result.field } }, result.status)
    return result instanceof Blob ? new Response(result) : json(result)
  })

  const client = createQueryClient()
  client.setDefaultOptions({ queries: { retry: false } })
  const router = createRouter({ routeTree, history: createMemoryHistory({ initialEntries: [path] }) })
  const view = render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router as never} />
    </QueryClientProvider>,
  )
  return { ...view, client, router, calls, replies, writes: () => calls.filter((c) => c.method !== 'GET'), user: userEvent.setup() }
}
