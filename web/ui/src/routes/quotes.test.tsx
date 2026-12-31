import { screen, waitFor, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

import type { BusinessDocument, Owner } from '@/lib/business-types'
import { ACCOUNTS, Refuse, renderApp, SALES } from '@/test/app'

const page = (items: unknown[]) => ({ items, next_cursor: null })
const NO_ADDRESS = { name: '', line1: '', line2: '', line3: '', line4: '', phone: '', fax: '', email: '' }
const OWNER: Owner = {
  id: 'c1', number: '000001', name: 'Riverside Bakery', active: true, currency: 'USD', address: NO_ADDRESS, notes: '', terms_id: null, tax_table_id: null,
  tax_included: null, shipping_address: NO_ADDRESS, discount: '0', credit_limit: '0.00', balance: '0.00', unused_credit: '0.00', version: 'o1',
}
const QUOTE: BusinessDocument = {
  id: 'q1', kind: 'quote', credit_note: false, number: 'Q-0001', owner_id: 'c1', owner_name: 'Riverside Bakery', reference: '', date_opened: '2026-03-02', date_posted: null,
  due_date: null, currency: 'USD', total: '1800.00', balance: '1800.00', status: 'open', valid_until: '2099-04-01', intro: 'Out of scope: photos', invoices: [],
  terms_id: null, terms_name: '', notes: '', printed_note: '', subtotal: '1800.00', tax: '0.00', taxes: [], applied: [], posted_account_id: null, transaction_id: null, version: 'v1',
  lines: [{
    id: 'l1', date: '2026-03-02', description: 'Design', action: '', notes: '', account_id: SALES.id, account_name: SALES.full_name, quantity: '1', price: '1800.00', taxable: false,
    tax_table_id: null, tax_table_name: '', tax_included: false, subtotal: '1800.00', tax: '0.00', discount: '0', discount_type: 'percent', discount_how: 'before_tax',
  }],
}
const ACCEPTED: BusinessDocument = { ...QUOTE, status: 'accepted', version: 'v2', invoices: [{ id: 'i9', number: '1013' }] }
const INVOICE: BusinessDocument = { ...QUOTE, id: 'i9', kind: 'invoice', number: '1013', status: 'draft', version: 'i1' }
const base = {
  'GET /accounts': page([...ACCOUNTS]), 'GET /customers': page([OWNER]), 'GET /customers/c1': OWNER, 'GET /quotes': page([QUOTE]), 'GET /quotes/q1': QUOTE,
  'GET /invoices/i9': INVOICE, 'GET /terms': page([]), 'GET /tax_tables': page([]), 'GET /customers/c1/open_items': { owner: OWNER, documents: [], credits: [] },
}
const open = (path: string, extra = {}, role: 'editor' | 'viewer' = 'editor') => renderApp(path, { role, replies: { ...base, ...extra } })

it('lists quotes with their own statuses and nothing about paying', async () => {
  open('/quotes')
  expect(await screen.findByRole('link', { name: 'Q-0001' })).toHaveAttribute('href', '/quotes/q1')
  const statuses = within(screen.getByLabelText('Status')).getAllByRole('option').map((o) => o.textContent)
  expect(statuses).toEqual(['Any status', 'Open', 'Accepted', 'Declined', 'Expired'])
  expect(screen.getByRole('columnheader', { name: 'Valid until' })).toBeInTheDocument()
  expect(screen.queryByRole('columnheader', { name: 'Left' })).toBeNull()
  expect(screen.queryByText('New credit note')).toBeNull()
})

it('sends a new quote with its text and end date, and never offers to post it', async () => {
  const { user, writes } = open('/quotes/new?owner=c1', { 'POST /quotes': QUOTE })
  await user.type(await screen.findByLabelText('Printed above the prices'), 'Out of scope: photos')
  await user.type(screen.getByLabelText('Description, line 1'), 'Design')
  await user.type(screen.getByLabelText('Price, line 1'), '1800')
  await user.type(screen.getByLabelText('Income account, line 1'), SALES.name)
  await user.keyboard('{Enter}')
  expect(screen.queryByRole('button', { name: /post/i })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Save quote' }))
  await waitFor(() => expect(writes()).toHaveLength(1))
  expect(writes()[0]!.body).toMatchObject({ owner_id: 'c1', intro: 'Out of scope: photos', valid_until: null })
  expect(writes()[0]!.body).not.toHaveProperty('credit_note')
  expect(await screen.findByRole('heading', { name: 'Quote Q-0001' })).toBeInTheDocument()
})

it('makes a draft invoice after asking, and opens it', async () => {
  const { user, writes } = open('/quotes/q1', { 'POST /quotes/q1/invoice': INVOICE })
  await user.click(await screen.findByRole('button', { name: 'Turn into invoice' }))
  expect(writes()).toHaveLength(0)
  await user.click(await screen.findByRole('button', { name: 'Make draft invoice' }))
  expect(await screen.findByRole('heading', { name: 'Invoice 1013' })).toBeInTheDocument()
  expect(writes()[0]!.body).toMatchObject({ version: 'v1' })
})

it('shows an accepted quote as it was agreed, and warns before invoicing it twice', async () => {
  const { user } = open('/quotes/q1', { 'GET /quotes/q1': ACCEPTED })
  expect(await screen.findByRole('link', { name: '1013' })).toHaveAttribute('href', '/invoices/i9')
  expect(screen.getByText('Out of scope: photos')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Save quote' })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Turn into invoice' }))
  expect(await screen.findByText(/already invoiced: 1013/)).toBeInTheDocument()
})

it('marks the answer and shows a refusal', async () => {
  const { user, writes } = open('/quotes/q1', { 'POST /quotes/q1/answer': new Refuse(422, 'invalid', 'Not now.') })
  await user.click(await screen.findByRole('button', { name: 'Actions for Quote Q-0001' }))
  await user.click(await screen.findByRole('menuitem', { name: 'Mark as accepted' }))
  expect(await screen.findByText('Not now.')).toBeInTheDocument()
  expect(writes()[0]!.body).toEqual({ version: 'v1', answer: 'accepted' })
})

it('lets a viewer look but not change', async () => {
  open('/quotes/q1', {}, 'viewer')
  expect(await screen.findByText('Out of scope: photos')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Turn into invoice' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Save quote' })).toBeNull()
})

it('asks before an answer or an invoice leaves out what was typed', async () => {
  const { user, writes } = open('/quotes/q1', { 'POST /quotes/q1/answer': ACCEPTED, 'POST /quotes/q1/invoice': INVOICE })
  const ask = vi.spyOn(window, 'confirm').mockReturnValue(false)
  const intro = await screen.findByLabelText('Printed above the prices')
  await user.type(intro, ' and hosting')
  const mark = async () => {
    await user.click(screen.getByRole('button', { name: 'Actions for Quote Q-0001' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Mark as accepted' }))
  }
  await mark()
  await user.click(screen.getByRole('button', { name: 'Turn into invoice' }))
  expect(ask).toHaveBeenCalledTimes(2)
  expect(screen.queryByRole('button', { name: 'Make draft invoice' })).toBeNull()
  expect(writes()).toHaveLength(0)
  expect(intro).toHaveValue('Out of scope: photos and hosting')
  ask.mockReturnValue(true)
  await mark()
  await waitFor(() => expect(writes()).toHaveLength(1))
  expect(ask).toHaveBeenCalledTimes(3)
  ask.mockRestore()
})
