import { useQuery } from '@tanstack/react-query'

import { api } from './api'
import type { BusinessDocument, Direct, DirectRow, DocumentLine, DocumentStatus, DocumentSummary, OpenItems, Owner, Payment, SideName, TaxTable, Terms } from './business-types'
import { absolute, add, compare, currencyPlaces, isZero, multiply, negate, parseInput, round, sign, subtract, type Decimal } from './money'
import { fetchAll, usePaged } from './queries'

/** Everything that differs between selling and buying. One set of screens reads its words and addresses from here. */
export const SIDES = {
  customer: {
    name: 'customer',
    title: 'Customer',
    owners: 'customers',
    ownersTitle: 'Customers',
    document: 'invoice',
    documentTitle: 'Invoice',
    documents: 'invoices',
    documentsTitle: 'Invoices',
    direct: 'Received without an invoice',
    owed: 'They owe us',
    pay: 'Receive payment',
    paid: 'Payment received',
    into: 'Deposit to',
    lineAccount: 'Income account',
    report: 'customer_report',
    accountType: 'RECEIVABLE',
  },
  vendor: {
    name: 'vendor',
    title: 'Vendor',
    owners: 'vendors',
    ownersTitle: 'Vendors',
    document: 'bill',
    documentTitle: 'Bill',
    documents: 'bills',
    documentsTitle: 'Bills',
    direct: 'Paid without a bill',
    owed: 'We owe them',
    pay: 'Make payment',
    paid: 'Payment made',
    into: 'Pay from',
    lineAccount: 'Expense account',
    report: 'vendor_report',
    accountType: 'PAYABLE',
  },
} as const
/** Quotes work like invoices that are never posted. */
export const QUOTES = { ...SIDES.customer, document: 'quote', documentTitle: 'Quote', documents: 'quotes', documentsTitle: 'Quotes' } as const
export type Side = (typeof SIDES)[SideName] | typeof QUOTES

export const sideOf = (kind: DocumentSummary['kind']): Side => (kind === 'quote' ? QUOTES : kind === 'invoice' ? SIDES.customer : SIDES.vendor)
export const documentTitle = (d: Pick<DocumentSummary, 'kind' | 'credit_note'>): string =>
  d.credit_note ? 'Credit note' : sideOf(d.kind).documentTitle

export const printedLabel = (d: Pick<DocumentSummary, 'kind' | 'credit_note'>): string => `Printed on the ${documentTitle(d).toLowerCase()}`

export const STATUS: Record<DocumentStatus, string> = {
  draft: 'Draft', open: 'Open', partly_paid: 'Partly paid', overdue: 'Overdue', paid: 'Paid', credit: 'Unused credit',
  accepted: 'Accepted', declined: 'Declined', expired: 'Expired',
}
export const statusesOf = (side: Side): DocumentStatus[] =>
  side.document === 'quote' ? ['open', 'accepted', 'declined', 'expired'] : ['draft', 'open', 'partly_paid', 'overdue', 'paid', 'credit']

/** A credit note takes away, so in a list next to invoices it reads as a negative amount. */
export const signed = (d: Pick<DocumentSummary, 'credit_note'>, amount: Decimal): Decimal => (d.credit_note ? negate(amount) : amount)

// Reading

export const useOwners = (side: Side, filters: { text?: string; active?: string } = {}) =>
  usePaged<Owner>([side.owners], `/${side.owners}`, { ...filters, limit: '100' })
/** Matched by name only. The totals per year cover all of them, not just the rows fetched. */
export function useDirect(side: Side, id: string) {
  const query = usePaged<DirectRow>([side.owners, 'direct', id], `/${side.owners}/${id}/direct`, { limit: '50' })
  return { ...query, years: (query.data?.pages[0] as Direct | undefined)?.years ?? [] }
}
/** Every active one, for a picker. */
export const useOwnerChoices = (side: Side) =>
  useQuery({ queryKey: [side.owners, 'choices'], queryFn: () => fetchAll<Owner>(`/${side.owners}`, { active: 'true', limit: '500' }) })
export const fetchOwner = (side: Side, id: string) => api<Owner>('GET', `/${side.owners}/${id}`)
export const useOwner = (side: Side, id: string | null) =>
  useQuery({ queryKey: [side.owners, 'one', id], queryFn: () => fetchOwner(side, id!), enabled: id !== null })
export const useOpenItems = (side: Side, id: string | null) =>
  useQuery({ queryKey: [side.owners, 'open', id], queryFn: () => api<OpenItems>('GET', `/${side.owners}/${id}/open_items`), enabled: id !== null })

export type DocumentFilters = { text?: string; status?: DocumentStatus; owner_id?: string; date_from?: string; date_to?: string }
export const useDocuments = (side: Side, filters: DocumentFilters = {}) =>
  usePaged<DocumentSummary>([side.documents], `/${side.documents}`, { ...filters, limit: '100' })
export const fetchDocument = (side: Side, id: string) => api<BusinessDocument>('GET', `/${side.documents}/${id}`)
export const useDocument = (side: Side, id: string) =>
  useQuery({ queryKey: [side.documents, 'one', id], queryFn: () => fetchDocument(side, id) })

export const fetchPayment = (id: string) => api<Payment>('GET', `/payments/${id}`)
export const useTerms = () => useQuery({ queryKey: ['terms'], queryFn: () => fetchAll<Terms>('/terms') })
export const useTaxTables = () => useQuery({ queryKey: ['tax_tables'], queryFn: () => fetchAll<TaxTable>('/tax_tables') })

// Lines of a draft

/** What is being typed in one line. Amounts are raw text. */
export type LineDraft = {
  key: string
  /** The line as the engine last sent it. */
  saved?: DocumentLine
  description: string
  account_id: string | null
  quantity: string
  price: string
  discount: string
  discount_type: 'percent' | 'amount'
  /** 'usual' leaves it to the customer's or vendor's own setting, 'none' is no tax, else a tax table. */
  tax: string
}

let made = 0
export const newLine = (start: Partial<LineDraft> = {}): LineDraft => ({
  key: `line${++made}`, description: '', account_id: null, quantity: '1', price: '', discount: '', discount_type: 'percent', tax: 'usual', ...start,
})

/** Drop zeros that only pad: "10.00" to "10". */
export const short = (value: Decimal) => (value.includes('.') ? value.replace(/\.?0+$/, '') : value)

export const lineFrom = (line: DocumentLine): LineDraft =>
  newLine({
    saved: line,
    description: line.description,
    account_id: line.account_id,
    quantity: short(line.quantity),
    price: line.price,
    discount: !line.discount || isZero(line.discount) ? '' : line.discount_type === 'percent' ? short(line.discount) : line.discount,
    discount_type: line.discount_type === 'amount' ? 'amount' : 'percent',
    tax: line.taxable && line.tax_table_id ? line.tax_table_id : 'none',
  })

/** Nothing typed. Its suggested account, quantity and discount do not count. */
export const isBlankLine = (l: LineDraft): boolean => !l.saved && !l.description.trim() && !l.price.trim()

export type LineProblems = Partial<Record<'description' | 'account_id' | 'quantity' | 'price' | 'discount' | 'tax', string>>

/** Typing "10%" or "$5" says which kind of discount it is, so the choice beside the field follows. */
export function typedDiscount(text: string): Partial<LineDraft> {
  if (text.includes('%')) return { discount: text.replace(/\s*%/g, ''), discount_type: 'percent' }
  return /[$£€]/.test(text) ? { discount: text, discount_type: 'amount' } : { discount: text }
}

/** Null if it cannot be read, or is more than everything. */
export function parseDiscount(l: Pick<LineDraft, 'discount' | 'discount_type'>, currency?: string): { discount: Decimal; discount_type: 'percent' | 'amount' } | null {
  if (!l.discount.trim()) return { discount: '0', discount_type: 'percent' }
  const percent = l.discount_type === 'percent'
  const discount = percent ? parseQuantity(l.discount) : parseInput(l.discount, currency)
  if (discount === null || sign(discount) < 0 || (percent && compare(discount, '100') > 0)) return null
  return { discount, discount_type: l.discount_type }
}

/** A currency sign here means the price went into the wrong field. */
const parseQuantity = (typed: string): Decimal | null => (/[$£€]/.test(typed) ? null : parseInput(typed))

/** Quantity times price, exactly, before any discount or tax. Null until both can be read. */
export function gross(l: LineDraft, currency?: string): Decimal | null {
  const quantity = parseQuantity(l.quantity)
  const price = parseInput(l.price, currency)
  return quantity === null || price === null ? null : multiply(quantity, price)
}

/**
 * What a line comes to while it is being typed. The discount is left on when working it out
 * would need the tax rules, which only the server knows. Then `discounted` is false.
 */
export function lineTotal(l: LineDraft, taxIncluded: boolean, currency?: string): { value: Decimal; discounted: boolean } | null {
  const full = gross(l, currency)
  if (full === null) return null
  const d = parseDiscount(l, currency)
  const cents = (value: Decimal) => round(value, currencyPlaces(currency))
  if (d && isZero(d.discount)) return { value: cents(full), discounted: true }
  if (!d || taxIncluded || l.saved?.discount_how === 'after_tax') return { value: cents(full), discounted: false }
  const off = d.discount_type === 'percent' ? multiply(multiply(full, d.discount), '0.01') : d.discount
  return { value: cents(subtract(full, off)), discounted: true }
}

/** Check the lines and turn them into what the API takes. Blank lines are left out. */
export function readLines(side: Side, lines: LineDraft[], taxIncluded: boolean | undefined, currency?: string) {
  const problems: Record<string, LineProblems> = {}
  const sent: { key: string; body: Record<string, unknown> }[] = []
  for (const l of lines) {
    if (isBlankLine(l)) continue
    const wrong: LineProblems = {}
    const quantity = parseQuantity(l.quantity)
    const price = parseInput(l.price, currency)
    const discount = parseDiscount(l, currency)
    if (!l.account_id) wrong.account_id = 'Choose an account.'
    if (quantity === null) wrong.quantity = l.quantity.trim() ? 'Enter the quantity as a number, such as 2.5.' : 'Enter a quantity.'
    if (price === null) wrong.price = l.price.trim() ? `Enter the price like 1,250.00${currency ? `, in ${currency}` : ''}.` : 'Enter a price.'
    if (side.name === 'customer' && !discount) wrong.discount = l.discount_type === 'percent' ? 'Enter a discount from 0 to 100%.' : `Enter the discount like 5.00${currency ? `, in ${currency}` : ''}.`
    else if (discount?.discount_type === 'amount' && quantity && price && compare(discount.discount, absolute(multiply(quantity, price))) > 0)
      wrong.discount = 'The discount is more than the line itself.'
    if (Object.keys(wrong).length) {
      problems[l.key] = wrong
      continue
    }
    const known = l.saved
    sent.push({
      key: l.key,
      body: {
        // Everything the screen does not show goes back as it came.
        ...(known ? { id: known.id, date: known.date, action: known.action, notes: known.notes } : {}),
        description: l.description.trim(),
        account_id: l.account_id,
        quantity,
        price,
        ...(side.name === 'customer' ? { ...discount, ...(known?.discount_how ? { discount_how: known.discount_how } : {}) } : {}),
        ...(l.tax === 'usual' ? {} : l.tax === 'none' ? { taxable: false, tax_table_id: null } : { taxable: true, tax_table_id: l.tax }),
        ...(taxIncluded !== undefined ? { tax_included: taxIncluded } : known ? { tax_included: known.tax_included } : {}),
      },
    })
  }
  return { sent, problems }
}

// Payments

/** Share an amount over documents in the order given, which is oldest first. Returns text for each row. */
export function spread(amount: Decimal, documents: { id: string; balance: Decimal }[]): Record<string, string> {
  let left = amount
  const shares: Record<string, string> = {}
  for (const d of documents) {
    if (sign(left) <= 0) break
    const take = compare(left, d.balance) < 0 ? left : d.balance
    shares[d.id] = take
    left = subtract(left, take)
  }
  return shares
}

export const sum = (values: (Decimal | null)[]): Decimal => add('0', ...values.filter((v) => v !== null))
