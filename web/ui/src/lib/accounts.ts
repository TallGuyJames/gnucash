import { negate, type Decimal } from './money'
import type { Account, AccountType } from './types'

/** Accounts whose normal balance is a credit. The engine reports those as negative. */
const CREDIT_TYPES: ReadonlySet<AccountType> = new Set(['LIABILITY', 'CREDIT', 'PAYABLE', 'INCOME', 'EQUITY'])

export const isCreditType = (type: AccountType): boolean => CREDIT_TYPES.has(type)

/** The one place where the engine's sign becomes the sign people expect to read. */
export const forDisplay = (amount: Decimal, type: AccountType): Decimal => (isCreditType(type) ? negate(amount) : amount)

type TypeInfo = { label: string; debit: string; credit: string; family: 'balance' | 'profit' | 'equity' | 'trading' }

const TYPES: Record<Exclude<AccountType, 'ROOT'>, TypeInfo> = {
  BANK: { label: 'Bank', debit: 'Deposit', credit: 'Payment', family: 'balance' },
  CASH: { label: 'Cash', debit: 'Receive', credit: 'Spend', family: 'balance' },
  ASSET: { label: 'Asset', debit: 'Increase', credit: 'Decrease', family: 'balance' },
  RECEIVABLE: { label: 'Customers owe us', debit: 'Invoice', credit: 'Payment', family: 'balance' },
  STOCK: { label: 'Stock', debit: 'Buy', credit: 'Sell', family: 'balance' },
  MUTUAL: { label: 'Mutual fund', debit: 'Buy', credit: 'Sell', family: 'balance' },
  CREDIT: { label: 'Credit card', debit: 'Payment', credit: 'Charge', family: 'balance' },
  LIABILITY: { label: 'Liability', debit: 'Decrease', credit: 'Increase', family: 'balance' },
  PAYABLE: { label: 'We owe vendors', debit: 'Payment', credit: 'Bill', family: 'balance' },
  INCOME: { label: 'Income', debit: 'Decrease', credit: 'Income', family: 'profit' },
  EXPENSE: { label: 'Expense', debit: 'Expense', credit: 'Refund', family: 'profit' },
  EQUITY: { label: 'Equity', debit: 'Decrease', credit: 'Increase', family: 'equity' },
  TRADING: { label: 'Trading', debit: 'Decrease', credit: 'Increase', family: 'trading' },
}

const UNKNOWN: TypeInfo = { label: 'Other', debit: 'Debit', credit: 'Credit', family: 'balance' }

export const typeInfo = (type: AccountType): TypeInfo => (type === 'ROOT' ? UNKNOWN : (TYPES[type] ?? UNKNOWN))

/** Types a person can pick for a new account. */
export const PICKABLE_TYPES = (Object.keys(TYPES) as Exclude<AccountType, 'ROOT'>[]).filter((t) => t !== 'TRADING')

/** Same rule as the engine: an account can only sit under one of its own family. */
export const canSitUnder = (child: AccountType, parent: AccountType): boolean =>
  parent === 'ROOT' || typeInfo(child).family === typeInfo(parent).family

/** Customer and vendor balances move only through invoices, bills and payments. */
export const isBusinessType = (type: AccountType): boolean => type === 'RECEIVABLE' || type === 'PAYABLE'
export const isSecurityType = (type: AccountType): boolean => type === 'STOCK' || type === 'MUTUAL'

/** Accounts that somebody can post to by hand. */
export const canPost = (a: Account): boolean => !a.placeholder && !a.hidden && !isBusinessType(a.type)

/** "ACME" from "NASDAQ::ACME"; currencies stay as they are. */
export const unitName = (currency: string): string => currency.split('::').pop() ?? currency

export type TreeRow = { account: Account; depth: number; hasChildren: boolean }

/** Flatten the tree, keeping the engine's own order. Accounts whose parent is missing (or is the root) start the tree. */
export function treeRows(accounts: Account[], options: { showHidden?: boolean; collapsed?: ReadonlySet<string> } = {}): TreeRow[] {
  const visible = accounts.filter((a) => a.type !== 'ROOT' && (options.showHidden || !a.hidden))
  const ids = new Set(visible.map((a) => a.id))
  const children = new Map<string | null, Account[]>()
  for (const account of visible) {
    let parent = account.parent_id
    if (parent !== null && !ids.has(parent)) {
      // The parent is the root, or it is hidden. A visible child of a hidden parent still has to show.
      parent = null
    }
    children.set(parent, [...(children.get(parent) ?? []), account])
  }

  const rows: TreeRow[] = []
  const walk = (parent: string | null, depth: number) => {
    for (const account of (children.get(parent) ?? [])) {
      const hasChildren = children.has(account.id)
      rows.push({ account, depth, hasChildren })
      if (hasChildren && !options.collapsed?.has(account.id)) walk(account.id, depth + 1)
    }
  }
  walk(null, 0)
  return rows
}

/** The account itself and everything below it: places it cannot be moved to. */
export function withDescendants(id: string, accounts: Account[]): Set<string> {
  const found = new Set([id])
  let grew = true
  while (grew) {
    grew = false
    for (const a of accounts) {
      if (a.parent_id && found.has(a.parent_id) && !found.has(a.id)) {
        found.add(a.id)
        grew = true
      }
    }
  }
  return found
}

/** Match by typing: every word must appear somewhere in the full name or code, best match first. */
export function searchAccounts(accounts: Account[], typed: string): Account[] {
  const query = typed.trim().toLowerCase()
  const words = query.split(/[\s:]+/).filter(Boolean)
  const rank = (a: Account): number => {
    const name = a.name.toLowerCase()
    if (a.code && a.code.toLowerCase() === query) return 0
    if (name === query || a.full_name.toLowerCase() === query) return 0
    if (name.startsWith(query)) return 1
    if (name.split(/\s+/).some((w) => w.startsWith(words[0] ?? ''))) return 2
    return name.includes(words[0] ?? '') ? 3 : 4
  }
  return accounts
    .filter((a) => {
      const haystack = `${a.code} ${a.full_name}`.toLowerCase()
      return words.every((w) => haystack.includes(w))
    })
    .sort((a, b) => (query ? rank(a) - rank(b) : 0) || a.full_name.localeCompare(b.full_name))
}
