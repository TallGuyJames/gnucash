import { forDisplay, treeRows, type TreeRow } from './accounts'
import { currencyPlaces, equal, negate, parseInput, withPlaces, type Decimal } from './money'
import type { Account, AccountType } from './types'

export type BudgetFrequency = 'monthly' | 'quarterly' | 'yearly' | 'custom'
export type BudgetSummary = {
  id: string
  name: string
  description: string
  frequency: BudgetFrequency
  start_date: string
  end_date: string
  periods: number
  version: string
}
export type Period = { start: string; end: string }
export type Budget = BudgetSummary & {
  period_dates: Period[]
  /** In the engine's sign, one entry for each period. */
  amounts: { account_id: string; account_name: string; amounts: (Decimal | null)[] }[]
}
export type Cell = { budget: Decimal | null; actual: Decimal; difference: Decimal | null }
export type ReportRow = {
  account_id: string
  account_name: string
  name: string
  parent_id: string | null
  type: AccountType
  currency: string
  periods: Cell[]
  total: Cell
}
export type BudgetReport = BudgetSummary & {
  period_dates: Period[]
  items: ReportRow[]
  totals: { currency: string; periods: Cell[]; total: Cell }[]
}

const month = new Intl.DateTimeFormat('en-US', { month: 'short', year: '2-digit', timeZone: 'UTC' })
const year = new Intl.DateTimeFormat('en-US', { year: 'numeric', timeZone: 'UTC' })
const utc = (iso: string) => new Date(`${iso}T00:00:00Z`)

/** "Jan 26", "Jan 26 – Mar 26" or "2026". */
export function periodName(p: Period): string {
  const [from, to] = [month.format(utc(p.start)), month.format(utc(p.end))]
  if (p.start.endsWith('-01-01') && p.end.endsWith('-12-31') && p.start.slice(0, 4) === p.end.slice(0, 4)) return year.format(utc(p.start))
  return from === to ? from : `${from} – ${to}`
}

/** The period today falls in, or null. */
export const currentPeriod = (periods: Period[], today: string): number | null => {
  const at = periods.findIndex((p) => p.start <= today && today <= p.end)
  return at < 0 ? null : at
}

const isFlow = (type: AccountType) => type === 'INCOME' || type === 'EXPENSE'

/** Income and expenses, and any other account the budget already has an amount for. */
export function gridRows(accounts: Account[], budget: Budget): TreeRow[] {
  const used = new Set(budget.amounts.map((a) => a.account_id))
  const parents = new Map(accounts.map((a) => [a.id, a.parent_id]))
  const keep = new Set<string>()
  for (const a of accounts) {
    if (!used.has(a.id) && (!isFlow(a.type) || a.hidden)) continue
    for (let id: string | null = a.id; id && !keep.has(id); id = parents.get(id) ?? null) keep.add(id)
  }
  return treeRows(accounts.filter((a) => keep.has(a.id)), { showHidden: true })
}

export const cellKey = (account: string, period: number): string => `${account} ${period}`

export const savedAmounts = (budget: Budget): Map<string, Decimal | null> =>
  new Map(budget.amounts.flatMap((a) => a.amounts.map((amount, i) => [cellKey(a.account_id, i), amount] as const)))

export type Change = { account_id: string; period: number; amount: Decimal | null }

/**
 * Turn typed cells into a request. People type income as a positive figure; the engine
 * keeps it negative. An empty cell clears the amount. Unchanged cells are left out.
 */
export function readEdits(edits: ReadonlyMap<string, string>, saved: ReadonlyMap<string, Decimal | null>, accounts: ReadonlyMap<string, Account>) {
  const changes: Change[] = []
  const wrong = new Set<string>()
  for (const [key, typed] of edits) {
    const [account_id = '', period = ''] = key.split(' ')
    const account = accounts.get(account_id)
    const before = saved.get(key) ?? null
    if (!account) continue
    if (!typed.trim()) {
      if (before !== null) changes.push({ account_id, period: parseInt(period, 10), amount: null })
      continue
    }
    const read = parseInput(typed)
    const amount = read === null ? null : withPlaces(read, currencyPlaces(account.currency))
    if (amount === null) wrong.add(key)
    else {
      const engine = forDisplay(amount, account.type)
      if (before === null || !equal(before, engine)) changes.push({ account_id, period: parseInt(period, 10), amount: engine })
    }
  }
  return { changes, wrong }
}

/**
 * Budget and actual as people read them. The difference is good news when positive: more
 * income, or less spent, than planned. For other accounts it is actual less budget.
 */
export function shown(cell: Cell, type: AccountType): Cell {
  const difference = cell.difference === null ? null : isFlow(type) ? cell.difference : forDisplay(negate(cell.difference), type)
  return { budget: cell.budget === null ? null : forDisplay(cell.budget, type), actual: forDisplay(cell.actual, type), difference }
}

/** Income less expenses: what is left over. */
export const shownTotal = (cell: Cell): Cell => ({
  budget: cell.budget === null ? null : negate(cell.budget), actual: negate(cell.actual), difference: cell.difference,
})
