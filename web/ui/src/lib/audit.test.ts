import { expect, it } from 'vitest'

import { PAPER } from '@/test/app'
import { changes, subject, whatHappened } from './audit'
import type { AuditEntry } from './types'

const entry = (extra: Partial<AuditEntry>): AuditEntry => ({ id: 1, at: '2026-03-02T10:00:00Z', email: 'pat@example.com', op: 'transactions.update', object_id: PAPER.id, outcome: 'ok', before: null, after: null, ...extra })

it('names what happened, also for records it has never heard of', () => {
  expect(whatHappened('transactions.create')).toBe('Added transaction')
  expect(whatHappened('users.delete')).toBe('Deleted person')
  expect(whatHappened('tax_tables.update')).toBe('Changed tax')
  expect(whatHappened('invoices.apply_credit')).toBe('Used credit on invoice')
  expect(whatHappened('scheduled.create')).toBe('Added schedule')
  expect(whatHappened('book.close_period')).toBe('Book: close period')
})

it('lists only what differs', () => {
  const after = { ...PAPER, description: 'Paper', version: 'v2' }
  expect(changes(entry({ before: PAPER, after }))).toEqual([{ label: 'Description', before: 'Paper and toner', after: 'Paper' }])
  expect(subject(entry({ before: PAPER, after }))).toBe('Paper')
})

it('names the stock a price is for', () => {
  expect(subject(entry({ op: 'prices.add', after: { id: 'p1', commodity: 'NYSE::ACME', currency: 'USD', price: '17.25' } }))).toBe('ACME')
})

it('reads a deletion in full', () => {
  const found = changes(entry({ before: PAPER, after: null }))
  expect(found.find((c) => c.label === 'Lines')?.before).toContain('Expenses:Office supplies: debit 100.00')
  expect(found.every((c) => c.after === '')).toBe(true)
})

it('shows an invoice without ids or raw data', () => {
  const lines = [{ id: 'l1', account_id: 'a1', account_name: 'Income:Sales', description: 'Menus', quantity: '10', price: '12.50', notes: '', taxable: false }]
  const invoice = { id: 'i1', kind: 'invoice', number: '000007', owner_id: 'c1', owner_name: 'Riverside Bakery', date_posted: null, lines }
  const posted = entry({ op: 'invoices.post', before: invoice, after: { ...invoice, date_posted: '2026-03-02', transaction_id: 't1' } })
  expect(subject(posted)).toBe('000007, Riverside Bakery')
  expect(changes(posted)).toEqual([{ label: 'Date posted', before: '', after: '2026-03-02' }])
  expect(changes(entry({ op: 'invoices.delete', before: invoice })).find((c) => c.label === 'Lines')?.before).toBe(
    'Account: Income:Sales, Description: Menus, Quantity: 10, Price: 12.50',
  )
})
