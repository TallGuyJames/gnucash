import { forDisplay, isCreditType, typeInfo } from './accounts'
import { addDays } from './dates'
import { absolute, add, sign, type Decimal } from './money'
import type { Account, AccountType } from './types'

// The shapes in web/api/routes/reconcile.py and imports.py. Amounts are in the engine's sign.

export type ReconcileItem = {
  split_id: string
  transaction_id: string
  date: string
  num: string
  description: string
  memo: string
  transfer_label: string
  amount: Decimal
  cleared: boolean
}

export type ReconcileView = {
  account_id: string
  last_date: string | null
  statement_date: string
  starting_balance: Decimal
  ending_balance: Decimal
  cleared_balance: Decimal
  difference: Decimal
  items: ReconcileItem[]
  version: string
  started_by: string
  started_at: string
  updated_by: string
  updated_at: string
}

export type OpenReconcile = Pick<ReconcileView, 'account_id' | 'statement_date' | 'ending_balance' | 'started_by' | 'updated_by' | 'updated_at'>

export type PastReconcile = {
  /** Null for transactions that were reconciled without a statement date. */
  statement_date: string | null
  count: number
  change: Decimal
  reconciled_balance: Decimal
  by: string | null
  at: string | null
}
export type PastReconciles = { items: PastReconcile[]; last_date: string | null; version: string }

export type RowAction = 'add' | 'match' | 'skip' | 'review'

export type ImportRow = {
  row: number
  date: string | null
  amount: Decimal | null
  description: string
  memo: string
  num: string
  /** Why this row cannot be imported. */
  problem: string | null
  match: { kind: 'imported' | 'changed' | 'same' | 'near'; split_id: string; transaction_id: string; date: string; description: string; other_id?: boolean; amount?: Decimal } | null
  suggested_account_id: string | null
  account_id: string | null
  action: RowAction
}
export type RowChange = { action?: Exclude<RowAction, 'review'>; account_id?: string | null; description?: string }

export type DateOrder = 'ymd' | 'mdy' | 'dmy'
export type DecimalMark = '.' | ','
export const COLUMN_ROLES = ['date', 'description', 'amount', 'money_in', 'money_out', 'memo', 'num', 'category', 'fitid'] as const
export type ColumnRole = (typeof COLUMN_ROLES)[number]
export type Mapping = { delimiter: ',' | ';' | '\t' | '|'; skip: number; negate?: boolean } & { [role in ColumnRole]?: number | null }

export type Need = 'date' | 'amount' | 'date_format' | 'decimal'

export type ImportSummary = {
  id: string
  file_name: string
  status: 'options' | 'review' | 'confirming' | 'done'
  account_id: string | null
  created_by: string
  created_at: string
  updated_by: string
  updated_at: string
}
export type ImportListed = ImportSummary & { row_count: number; name: string }

export type ImportDraft = ImportSummary & {
  options: { date_format?: DateOrder | null; decimal?: DecimalMark | null }
  statement: {
    name: string
    currency: string | null
    ending_balance: Decimal | null
    ending_date: string | null
    warnings: string[]
    format: string
    needs: Need[]
    csv: { mapping: Mapping; width: number; header: string[]; preview: string[][] } | null
  }
  rows: ImportRow[]
  version: string
  result: { created: string[]; matched: string[] } | null
  imported_before: { id: string; by: string; at: string } | null
}

/** Accounts that get statements. */
export const hasStatements = (a: Account): boolean =>
  !a.placeholder && !a.hidden && ['BANK', 'CREDIT', 'CASH', 'LIABILITY', 'ASSET'].includes(a.type)

/** Headings for the two amount columns: engine debits, then engine credits. */
export function moneyColumns(type: AccountType): { debit: string; credit: string } {
  return isCreditType(type) ? typeInfo(type) : { debit: 'Money in', credit: 'Money out' }
}

/** The amount for one of the two columns, without a sign, or null if it belongs in the other. */
export const inColumn = (amount: Decimal | null, side: 'debit' | 'credit'): Decimal | null =>
  amount !== null && (sign(amount) < 0) === (side === 'credit') ? absolute(amount) : null

const lastOfMonth = (year: number, month: number) => new Date(Date.UTC(year, month, 0)).toISOString().slice(0, 10)

/** Statements usually come monthly: the same day a month later, month end after month end, never in the future. */
export function nextStatementDate(last: string | null, today: string): string {
  if (!last) return today
  const [year = 0, month = 0] = last.split('-').map((part) => parseInt(part, 10))
  const end = lastOfMonth(year, month + 1)
  const monthEnd = addDays(last, 1).endsWith('-01')
  const same = `${end.slice(0, 8)}${last.slice(8)}`
  const next = monthEnd || same > end ? end : same
  return next > today ? today : next
}

const long = new Intl.DateTimeFormat(undefined, { year: 'numeric', month: 'long', day: 'numeric', timeZone: 'UTC' })
/** With the month as a word, so that nobody can mistake it for the day. */
export const longDate = (iso: string): string => long.format(new Date(`${iso}T00:00:00Z`))

// Which column is which

export const roleOf = (mapping: Mapping, column: number): ColumnRole | '' => COLUMN_ROLES.find((role) => mapping[role] === column) ?? ''

/** Only what a mapping is made of. The server's answer also carries the date format and decimal mark, and refuses them back. */
export const mappingOf = (m: Mapping): Mapping => ({
  delimiter: m.delimiter, skip: m.skip, negate: m.negate ?? false, ...Object.fromEntries(COLUMN_ROLES.map((role) => [role, m[role] ?? null])),
})

/** Each role has one column and each column one role. One amount column rules out separate ones. */
export function setRole(mapping: Mapping, column: number, role: ColumnRole | ''): Mapping {
  const next = { ...mapping }
  for (const each of COLUMN_ROLES) if (next[each] === column) next[each] = null
  if (role) next[role] = column
  if (role === 'amount') next.money_in = next.money_out = null
  if (role === 'money_in' || role === 'money_out') next.amount = null
  return next
}

// Reviewing rows

/** A person still has to say something about this row. */
export const needsChoice = (r: ImportRow): boolean => r.action === 'review' || (r.action === 'add' && !r.account_id)

/** Rows that will be added although the book has something like them. The one way to enter a statement twice. */
export const addedAnyway = (rows: ImportRow[]): number => rows.filter((r) => r.action === 'add' && r.match).length

export type Filter = 'all' | 'choice' | 'add' | 'match' | 'skip'
export const inFilter = (r: ImportRow, filter: Filter): boolean =>
  filter === 'all' || (filter === 'choice' ? needsChoice(r) : r.action === filter)

/** The same payee usually goes to the same place: other rows with this description and no account yet. */
export const alike = (rows: ImportRow[], row: ImportRow): ImportRow[] =>
  rows.filter((r) => r.row !== row.row && r.action === 'add' && !r.account_id && r.description.toLowerCase() === row.description.toLowerCase())

export type Summary = {
  add: number
  match: number
  skip: number
  debit: Decimal
  credit: Decimal
  /** What goes to each account, most transactions first. */
  accounts: { id: string; count: number; amount: Decimal }[]
}

export function summarize(rows: ImportRow[]): Summary {
  const added = rows.filter((r) => r.action === 'add')
  const accounts = new Map<string, { count: number; amounts: Decimal[] }>()
  for (const r of added) {
    const entry = accounts.get(r.account_id ?? '') ?? { count: 0, amounts: [] }
    entry.count++
    entry.amounts.push(r.amount ?? '0')
    accounts.set(r.account_id ?? '', entry)
  }
  const total = (side: 'debit' | 'credit') => add('0', ...added.map((r) => inColumn(r.amount, side) ?? '0'))
  return {
    add: added.length,
    match: rows.filter((r) => r.action === 'match').length,
    skip: rows.filter((r) => r.action === 'skip').length,
    debit: total('debit'),
    credit: total('credit'),
    accounts: [...accounts]
      .map(([id, { count, amounts }]) => ({ id, count, amount: add(...amounts) }))
      .sort((a, b) => b.count - a.count),
  }
}

/** "1 transaction", "1,200 transactions". */
export const count = (n: number, one: string, many = `${one}s`): string => `${n.toLocaleString()} ${n === 1 ? one : many}`

/** A balance as the statement prints it. Works both ways. */
export const asOnStatement = (amount: Decimal, account: Account): Decimal => forDisplay(amount, account.type)
