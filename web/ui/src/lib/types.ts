import type { Decimal } from './money'

// The shapes in web/ARCHITECTURE.md.

export type Role = 'viewer' | 'editor' | 'admin'

export type Me = {
  email: string
  role: Role
  /** The business this book belongs to. */
  instance_name?: string | null
  accent?: string | null
  /** The book's main currency. */
  currency?: string | null
}

export type AccountType =
  | 'BANK' | 'CASH' | 'ASSET' | 'CREDIT' | 'LIABILITY' | 'STOCK' | 'MUTUAL' | 'INCOME' | 'EXPENSE' | 'EQUITY'
  | 'RECEIVABLE' | 'PAYABLE' | 'TRADING' | 'ROOT'

export type Account = {
  id: string
  name: string
  full_name: string
  code: string
  description: string
  type: AccountType
  parent_id: string | null
  /** 'USD', or 'NASDAQ::ACME' for a security. */
  currency: string
  placeholder: boolean
  hidden: boolean
  /** Engine sign: debits positive. Show it through `forDisplay`. */
  balance: Decimal
  reconciled_balance: Decimal
  /** Own balance plus every account below it. */
  total_balance?: Decimal
  version: string
}

/** n not reconciled, c cleared, y reconciled, f frozen, v void. */
export type Reconcile = 'n' | 'c' | 'y' | 'f' | 'v'

export type Split = {
  id: string
  account_id: string
  account_name: string
  memo: string
  action: string
  /** In the transaction's currency. */
  value: Decimal
  /** In the account's currency. */
  amount: Decimal
  reconcile: Reconcile
}

export type Transaction = {
  id: string
  date: string
  num: string
  description: string
  notes: string
  currency: string
  splits: Split[]
  void: boolean
  void_reason: string | null
  /** Why the engine will not let this be edited, such as a posted invoice. */
  read_only_reason?: string | null
  version: string
}

export type RegisterRow = {
  transaction: Transaction
  split_id: string
  amount: Decimal
  running_balance: Decimal
  transfer_label: string
}

export type Page<T> = { items: T[]; next_cursor: string | null }

export type User = { email: string; role: Role }

export type AuditEntry = {
  id: string | number
  at: string
  email: string
  op: string
  object_id: string | null
  /** 'unknown': the server stopped before it could tell whether this was saved. */
  outcome: 'ok' | 'unknown'
  before: unknown
  after: unknown
}

export type Period = { date_from: string; date_to: string; income: Decimal | null; expense: Decimal | null; net: Decimal | null }

/** What is owed is positive on both sides. A figure is null when part of it has no exchange rate. */
export type Dashboard = {
  currency?: string
  cash?: Decimal | null
  receivables?: Decimal | null
  receivables_overdue?: Decimal | null
  payables?: Decimal | null
  payables_overdue?: Decimal | null
  /** Payments and credit notes not used on anything yet. */
  customer_credit?: Decimal | null
  vendor_credit?: Decimal | null
  month?: Period
  fiscal_year?: Period
  recent?: Transaction[] | null
}

export type Book = { currency: string; read_only: boolean; account_count: number }
export type Currency = { code: string; name: string; fraction: number }

export type ReportOption = {
  id: string
  label: string
  type: 'date' | 'choice' | 'bool' | 'text' | 'account' | 'accounts' | 'currency' | 'customer' | 'vendor' | 'invoice' | 'budget'
  required: boolean
  default: string | boolean | string[] | null
  choices: { value: string; label: string }[]
  help: string
}
export type Report = { id: string; title: string; description: string; group: string; options: ReportOption[] }
export type ReportValues = Record<string, string | boolean | string[]>

export type Company = {
  name: string
  address: string
  contact: string
  phone: string
  fax: string
  email: string
  website: string
  tax_id: string
}
export type BookSettings = { company: Company; /** "MM-DD" */ fiscal_year_start: string; /** What a new invoice says until it is changed there. */ default_printed_note: string; /** Absent on a server that cannot close periods. */ closed_through?: string | null; version: string }
export type Chart = { id: string; title: string; short_description: string; description: string; accounts: { full_name: string; type: AccountType }[] }
