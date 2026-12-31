import type { Decimal } from './money'

export type SideName = 'customer' | 'vendor'

export type Address = {
  name: string; line1: string; line2: string; line3: string; line4: string; phone: string; fax: string; email: string
}

/** A customer or a vendor. Balances are positive when money is owed: to us by a customer, by us to a vendor. */
export type Owner = {
  id: string
  number: string
  name: string
  active: boolean
  currency: string
  address: Address
  notes: string
  terms_id: string | null
  /** Null means the book's usual tax table. */
  tax_table_id: string | null
  tax_included: boolean | null
  // Customers only.
  shipping_address?: Address
  discount?: Decimal
  credit_limit?: Decimal
  balance: Decimal
  /** Payments that no document has used yet. Credit notes are not in here. */
  unused_credit: Decimal
  version: string
}

export type DocumentStatus = 'draft' | 'open' | 'partly_paid' | 'paid' | 'overdue' | 'credit' | QuoteAnswer | 'expired'
/** What a customer said to a quote. */
export type QuoteAnswer = 'open' | 'accepted' | 'declined'

/** One row of a list. Amounts are positive, also for a credit note. */
export type DocumentSummary = {
  id: string
  kind: 'invoice' | 'bill' | 'quote'
  credit_note: boolean
  number: string
  owner_id: string
  owner_name: string
  reference: string
  date_opened: string
  date_posted: string | null
  due_date: string | null
  currency: string
  total: Decimal
  /** Left to pay, or left to use of a credit note. */
  balance: Decimal
  status: DocumentStatus
  // Quotes only.
  valid_until?: string | null
}

export type DocumentLine = {
  id: string
  date: string
  description: string
  action: string
  notes: string
  account_id: string
  account_name: string
  quantity: Decimal
  price: Decimal
  taxable: boolean
  tax_table_id: string | null
  tax_table_name: string
  tax_included: boolean
  subtotal: Decimal
  tax: Decimal
  // Invoices only.
  discount?: Decimal
  discount_type?: 'percent' | 'amount'
  discount_how?: 'before_tax' | 'same_time' | 'after_tax'
}

export type Applied = {
  transaction_id: string
  kind: 'payment' | 'credit'
  date: string
  number: string
  amount: Decimal
  documents: { id: string; label: string }[]
}

export type BusinessDocument = DocumentSummary & {
  terms_id: string | null
  terms_name: string
  /** Ours alone. */
  notes: string
  /** The other side reads this on the PDF. */
  printed_note: string
  lines: DocumentLine[]
  subtotal: Decimal
  tax: Decimal
  taxes: { account_id: string; account_name: string; amount: Decimal }[]
  applied: Applied[]
  posted_account_id: string | null
  transaction_id: string | null
  // Quotes only.
  /** Printed above the prices. */
  intro?: string
  /** Made from this quote. */
  invoices?: { id: string; number: string }[]
  version: string
}

export type Credit = { kind: 'credit_note' | 'payment'; id: string; number: string; date: string; account_id: string; available: Decimal }
export type OpenItems = { owner: Owner; documents: DocumentSummary[]; credits: Credit[] }

export type ActivityRow = {
  kind: 'invoice' | 'bill' | 'credit_note' | 'payment' | 'refund'
  id: string
  transaction_id: string
  date: string
  due_date: string | null
  number: string
  amount: Decimal
  running_balance: Decimal
}

/** Money that moved under this name without a bill or an invoice. */
export type DirectRow = { transaction_id: string; date: string; number: string; memo: string; accounts: string[]; amount: Decimal }
export type Direct = { items: DirectRow[]; next_cursor: string | null; years: { year: number; total: Decimal }[] }

export type Payment = {
  id: string
  /** "credit" puts a credit note on a document. No money moves. */
  kind: 'payment' | 'refund' | 'credit'
  owner_kind: SideName
  owner_id: string
  owner_name: string
  date: string
  number: string
  memo: string
  currency: string
  amount: Decimal
  account_id: string | null
  account_name: string
  transfer_amount: Decimal | null
  transfer_currency: string | null
  documents: { id: string; kind: 'invoice' | 'bill'; label: string; amount: Decimal }[]
  unused: Decimal
  reconciled: boolean
  version: string
}

export type Terms = {
  id: string
  name: string
  description: string
  type: 'days' | 'day_of_month'
  due_days: number
  discount_days: number
  discount: Decimal
  cutoff: number
  version: string
}

export type TaxTable = {
  id: string
  name: string
  entries: { account_id: string; account_name: string; type: 'percent' | 'amount'; amount: Decimal }[]
  version: string
}
