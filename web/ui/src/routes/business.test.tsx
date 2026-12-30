import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

import type { BusinessDocument, DocumentLine, DocumentSummary, OpenItems, Owner, Payment } from '@/lib/business-types'
import { ACCOUNTS, CHECKING, LOST, Refuse, renderApp, SALES, SUPPLIES } from '@/test/app'

const page = (items: unknown[]) => ({ items, next_cursor: null })
const NO_ADDRESS = { name: '', line1: '', line2: '', line3: '', line4: '', phone: '', fax: '', email: '' }
const OWNER: Owner = {
  id: 'c1', number: '000001', name: 'Riverside Bakery', active: true, currency: 'USD', address: { ...NO_ADDRESS, line1: '4 Mill Road', line2: 'Springfield' },
  notes: '', terms_id: 't1', tax_table_id: 'x1', tax_included: null, shipping_address: NO_ADDRESS, discount: '10', credit_limit: '0.00', balance: '150.00',
  unused_credit: '0.00', version: 'o1',
}
const VENDOR: Owner = { ...OWNER, id: 'v1', name: 'Paper Supply', tax_table_id: null, shipping_address: undefined, discount: undefined, credit_limit: undefined }
const LINE: DocumentLine = {
  id: 'l1', date: '2026-03-02', description: 'Menus', action: '', notes: '', account_id: SALES.id, account_name: SALES.full_name, quantity: '10', price: '12.50',
  taxable: true, tax_table_id: 'x1', tax_table_name: 'Sales tax', tax_included: false, subtotal: '112.50', tax: '9.28', discount: '10', discount_type: 'percent',
  discount_how: 'before_tax',
}
const SUMMARY: DocumentSummary = {
  id: 'i1', kind: 'invoice', credit_note: false, number: '000007', owner_id: 'c1', owner_name: 'Riverside Bakery', reference: '', date_opened: '2026-03-02',
  date_posted: null, due_date: null, currency: 'USD', total: '121.78', balance: '121.78', status: 'draft',
}
const DRAFT: BusinessDocument = {
  ...SUMMARY, terms_id: 't1', terms_name: 'Net 30', notes: '', printed_note: '', lines: [LINE], subtotal: '112.50', tax: '9.28',
  taxes: [{ account_id: 'a', account_name: 'Liabilities:Sales tax', amount: '9.28' }], applied: [], posted_account_id: null, transaction_id: null, version: 'd1',
}
const POSTED: BusinessDocument = { ...DRAFT, status: 'open', date_posted: '2026-03-02', due_date: '2026-04-01', posted_account_id: 'ar', transaction_id: 'tx', version: 'd2' }
const row = (id: string, number: string, balance: string): DocumentSummary => ({ ...SUMMARY, id, number, balance, total: balance, status: 'open', date_posted: '2026-03-02', due_date: '2026-04-01' })
const OPEN: OpenItems = { owner: OWNER, documents: [row('i2', '000002', '100.00'), row('i3', '000003', '50.00')], credits: [] }
const PAID: Payment = {
  id: 'p1', kind: 'payment', owner_kind: 'customer', owner_id: 'c1', owner_name: 'Riverside Bakery', date: '2026-03-09', number: '', memo: '', currency: 'USD', amount: '120.00',
  account_id: CHECKING.id, account_name: CHECKING.full_name, transfer_amount: '120.00', transfer_currency: 'USD',
  documents: [{ id: 'i2', kind: 'invoice', label: 'Invoice 000002', amount: '100.00' }], unused: '20.00', reconciled: false, version: 'p1',
}
const base = {
  'GET /accounts': page([...ACCOUNTS]),
  'GET /customers': page([OWNER]), 'GET /customers/c1': OWNER, 'GET /customers/c1/open_items': OPEN, 'GET /customers/c1/activity': page([]), 'GET /customers/c1/direct': { ...page([]), years: [] },
  'GET /vendors': page([VENDOR]), 'GET /vendors/v1': VENDOR, 'GET /invoices': page([SUMMARY]), 'GET /invoices/i1': DRAFT, 'GET /payments/p1': PAID,
  'GET /terms': page([{ id: 't1', name: 'Net 30', description: '', type: 'days', due_days: 30, discount_days: 0, discount: '0', cutoff: 0, version: 't' }]),
  'GET /terms/t1/due_date': { due_date: '2026-04-01' },
  'GET /tax_tables': page([{ id: 'x1', name: 'Sales tax', entries: [], version: 'x' }]),
  'GET /currencies': page([]),
  'GET /settings': { company: {}, fiscal_year_start: '01-01', default_printed_note: '', version: 's1' },
}
const editor = (path: string, extra = {}) => renderApp(path, { replies: { ...base, ...extra } })

it('asks for no more than the server allows in one page', async () => {
  const { calls } = editor('/invoices/new')
  await screen.findByRole('option', { name: 'Riverside Bakery' })
  for (const c of calls) expect(parseInt(c.params.get('limit') ?? '1', 10)).toBeLessThanOrEqual(500)
})

it('sends a new customer as typed, with the address on its own lines', async () => {
  const { user, writes } = editor('/customers', { 'POST /customers': OWNER })
  await user.click(await screen.findByRole('button', { name: 'New customer' }))
  await user.type(screen.getByLabelText('Name'), 'Riverside Bakery')
  await user.type(screen.getByLabelText('Billing address'), '4 Mill Road{Enter}Springfield')
  await user.type(screen.getByLabelText('Usual discount (%)'), '10%')
  await user.click(screen.getByRole('button', { name: 'Add customer' }))
  expect(await screen.findByRole('heading', { name: 'Riverside Bakery' })).toBeVisible()
  expect(writes()[0]!.body).toEqual({
    name: 'Riverside Bakery', address: { line1: '4 Mill Road', line2: 'Springfield' }, discount: '10', request_id: expect.any(String),
  })
})

it('sends only what changed when a customer is edited', async () => {
  const { user, writes } = editor('/customers/c1', { 'PATCH /customers/c1': OWNER })
  await user.click(await screen.findByRole('button', { name: 'Edit' }))
  await user.type(screen.getByLabelText('Phone'), '555 0101')
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  await waitFor(() => expect(writes()[0]?.body).toEqual({ version: 'o1', address: { phone: '555 0101' } }))
})

it('shows what a vendor was paid without a bill, with a total per year', async () => {
  editor('/vendors/v1', {
    'GET /vendors/v1/open_items': { owner: VENDOR, documents: [], credits: [] }, 'GET /vendors/v1/activity': page([]),
    'GET /vendors/v1/direct': { ...page([{ transaction_id: 't9', date: '2026-01-05', number: '', memo: 'Check 7', accounts: ['Expenses:Subcontractors'], amount: '20.50' }]),
      years: [{ year: 2026, total: '920.50' }] },
  })
  const panel = await screen.findByRole('region', { name: 'Paid without a bill' })
  expect(within(panel).getAllByRole('link', { name: 'Check 7' })[0]).toHaveAttribute('href', '/transactions/t9')
  expect(panel).toHaveTextContent('920.50')
  expect(panel).toHaveTextContent('Expenses:Subcontractors')
})

it('hides every change from a viewer', async () => {
  renderApp('/customers/c1', { role: 'viewer', replies: base })
  expect(await screen.findByRole('link', { name: 'Statement' })).toBeVisible()
  for (const name of [/New invoice/, /Receive payment/]) expect(screen.queryByRole('link', { name })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull()
})

it('shows a draft to a viewer without fields', async () => {
  renderApp('/invoices/i1', { role: 'viewer', replies: base })
  expect((await screen.findAllByText('121.78')).length).toBeGreaterThan(0)
  expect(screen.queryByLabelText('Date')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Post' })).toBeNull()
})

it('writes an invoice with the keyboard and leaves the arithmetic to the server', async () => {
  const { user, writes } = editor('/invoices/new?owner=c1', { 'POST /invoices': DRAFT })
  await user.click(await screen.findByLabelText('Description, line 1'))
  await user.keyboard('Menus{Tab}sales{Tab}10{Tab}12.5{Tab}')
  // The customer's own discount is already there.
  expect(screen.getByLabelText('Discount, line 1')).toHaveValue('10')
  expect(screen.getByLabelText('Discount in, line 1')).toHaveDisplayValue('%')
  expect(screen.getByText('112.50')).toBeVisible()
  expect(screen.getByText('Save to work out the total.')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Save draft' }))
  expect(await screen.findByRole('heading', { name: 'Invoice 000007' })).toHaveFocus()
  expect(writes()).toHaveLength(1)
  expect(writes()[0]!.body).toMatchObject({
    owner_id: 'c1', credit_note: false, lines: [{ description: 'Menus', account_id: SALES.id, quantity: '10', price: '12.50', discount: '10', discount_type: 'percent' }],
  })
  // Terms and tax were left alone, so the server's rules for this customer decide.
  expect(writes()[0]!.body).not.toHaveProperty('terms_id')
  expect((writes()[0]!.body.lines as object[])[0]).not.toHaveProperty('tax_table_id')
})

it('uses the same request id when the answer was lost', async () => {
  let answer: unknown = LOST
  const { user, writes } = editor('/invoices/new?owner=c1', { 'POST /invoices': () => answer })
  await user.click(await screen.findByLabelText('Description, line 1'))
  await user.keyboard('Menus{Tab}sales{Tab}{Tab}5{Tab}')
  await user.click(screen.getByRole('button', { name: 'Save draft' }))
  expect(await screen.findByText(/it will not be entered twice/)).toBeVisible()
  answer = DRAFT
  await user.click(screen.getByRole('button', { name: 'Save draft' }))
  await screen.findByRole('heading', { name: 'Invoice 000007' })
  expect(writes()[1]!.body.request_id).toBe(writes()[0]!.body.request_id)
})

it('puts a refused line on that line, not counting blank ones', async () => {
  const { user } = editor('/invoices/i1', { 'PATCH /invoices/i1': new Refuse(422, 'invalid', 'That line is too large.', 'lines.1.price') })
  await user.type(await screen.findByLabelText('Description, line 2'), 'Gold leaf')
  await user.type(screen.getByLabelText('Price, line 2'), '9')
  await user.click(screen.getByRole('button', { name: 'Save draft' }))
  expect(await screen.findByText('That line is too large.')).toBeVisible()
  expect(screen.getByLabelText('Price, line 2')).toBeInvalid()
  expect(screen.getByLabelText('Price, line 1')).toBeValid()
})

it('saves before it posts, and lets the terms set the due date', async () => {
  const { user, writes } = editor('/invoices/i1', { 'PATCH /invoices/i1': { ...DRAFT, version: 'd9' }, 'POST /invoices/i1/post': POSTED })
  await user.type(await screen.findByLabelText('Their reference'), 'PO 7')
  await user.click(screen.getByRole('button', { name: 'Save and post' }))
  const box = await screen.findByRole('dialog')
  await waitFor(() => expect(within(box).getByLabelText('Due')).toHaveValue('2026-04-01'))
  // On a phone it would lie over the button below.
  expect(screen.queryByText('Draft saved')).toBeNull()
  await user.click(within(box).getByRole('button', { name: 'Post' }))
  await waitFor(() => expect(writes()).toHaveLength(2))
  expect(writes()[0]!.method).toBe('PATCH')
  expect(writes()[1]!.body).toMatchObject({ date: '2026-03-02' })
  expect(writes()[1]!.body).not.toHaveProperty('due_date')
})

it('lists every tax directly in the totals, as screen readers need', async () => {
  editor('/invoices/i1', { 'GET /invoices/i1': POSTED })
  const tax = await screen.findByText('Sales tax', { selector: 'dt' })
  expect(tax.parentElement!.parentElement!.tagName).toBe('DL')
})

it('has no discount on a bill', async () => {
  const { user, writes } = editor('/bills/new?owner=v1', { 'POST /bills': { ...DRAFT, kind: 'bill', owner_id: 'v1' }, 'GET /bills/i1': { ...DRAFT, kind: 'bill', owner_id: 'v1' } })
  await user.click(await screen.findByLabelText('Description, line 1'))
  expect(screen.queryByLabelText('Discount, line 1')).toBeNull()
  await user.keyboard('Paper{Tab}office{Tab}2{Tab}31.40{Tab}')
  await user.click(screen.getByRole('button', { name: 'Save draft' }))
  await waitFor(() => expect(writes()[0]?.body.lines).toEqual([{ description: 'Paper', account_id: SUPPLIES.id, quantity: '2', price: '31.40' }]))
})

it('says why a paid invoice cannot be unposted', async () => {
  const { user } = editor('/invoices/i1', { 'GET /invoices/i1': POSTED, 'POST /invoices/i1/unpost': new Refuse(409, 'conflict', 'This invoice has payments or credits on it.') })
  await user.click(await screen.findByRole('button', { name: /^Actions for/ }))
  await user.click(await screen.findByRole('menuitem', { name: 'Unpost' }))
  await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Unpost' }))
  expect(await screen.findByText('This invoice has payments or credits on it.')).toBeVisible()
})

it('offers only credit that sits in the same account', async () => {
  const credit = (id: string, account_id: string) => ({ kind: 'payment', id, number: id, date: '2026-03-01', account_id, available: '20.00' })
  const { user, writes } = editor('/invoices/i1', {
    'GET /invoices/i1': POSTED, 'GET /customers/c1/open_items': { ...OPEN, credits: [credit('k1', 'ar'), credit('k2', 'elsewhere')] }, 'POST /invoices/i1/apply_credit': POSTED,
  })
  await user.click(await screen.findByRole('button', { name: 'Use credit' }))
  const box = await screen.findByRole('dialog')
  expect(within(box).getAllByRole('checkbox')).toHaveLength(1)
  await user.click(within(box).getByRole('button', { name: 'Use credit' }))
  await waitFor(() => expect(writes()[0]?.body).toEqual({ credit_ids: ['k1'] }))
})

const payment = (extra = {}) => editor('/payments/new?side=customer&owner=c1', { 'POST /payments': PAID, ...extra })

it('shares a payment over open invoices, oldest first, and names what is left as credit', async () => {
  const { user, writes } = payment()
  await user.type(await screen.findByLabelText('Amount (USD)'), '170')
  expect(screen.getByLabelText('Pay 000002')).toHaveValue('100.00')
  expect(screen.getByLabelText('Pay 000003')).toHaveValue('50.00')
  expect(screen.getByText(/will stay as credit for Riverside Bakery/)).toHaveTextContent('20.00')
  await user.click(screen.getByRole('button', { name: 'Save payment' }))
  // The only bank account in dollars was chosen already.
  await waitFor(() => expect(writes()[0]?.body).toMatchObject({
    owner_id: 'c1', amount: '170.00', account_id: CHECKING.id, documents: [{ id: 'i2', amount: '100.00' }, { id: 'i3', amount: '50.00' }],
  }))
})

it('never changes a typed amount when a row changes', async () => {
  const { user } = payment()
  await user.type(await screen.findByLabelText('Amount (USD)'), '100')
  await user.clear(screen.getByLabelText('Pay 000002'))
  await user.type(screen.getByLabelText('Pay 000002'), '60')
  expect(screen.getByLabelText('Amount (USD)')).toHaveValue('100.00')
  expect(screen.getByText(/will stay as credit/)).toHaveTextContent('40.00')
})

it('adds up the rows while no amount is typed, and refuses too much', async () => {
  const { user, writes } = payment()
  await user.click(await screen.findByRole('button', { name: 'All of 000002' }))
  await user.click(screen.getByRole('button', { name: 'All of 000003' }))
  expect(screen.getByLabelText('Amount (USD)')).toHaveValue('150.00')
  await user.clear(screen.getByLabelText('Pay 000003'))
  await user.type(screen.getByLabelText('Pay 000003'), '50.01')
  await user.click(screen.getByRole('button', { name: 'Save payment' }))
  expect(await screen.findByText('This is more than what is left.')).toBeVisible()
  expect(writes()).toHaveLength(0)
})

it('asks before a reconciled payment is deleted, and says so to the server', async () => {
  const { user, calls } = editor('/payments/p1', { 'GET /payments/p1': { ...PAID, reconciled: true }, 'DELETE /payments/p1': {} })
  await user.click(await screen.findByRole('button', { name: 'Delete' }))
  const box = await screen.findByRole('dialog')
  expect(box).toHaveTextContent(/has been reconciled/)
  await user.click(within(box).getByRole('button', { name: 'Delete payment' }))
  await waitFor(() => expect(calls.find((c) => c.method === 'DELETE')?.params.get('confirm_reconciled')).toBe('true'))
})

it('keeps the filter in the address, so a list of overdue invoices can be bookmarked', async () => {
  const { user, calls, router } = editor('/invoices')
  await user.selectOptions(await screen.findByLabelText('Status'), 'overdue')
  await waitFor(() => expect(router.state.location.search).toEqual({ status: 'overdue' }))
  await waitFor(() => expect(calls.some((c) => c.path === '/invoices' && c.params.get('status') === 'overdue')).toBe(true))
})

it('takes a retried draft as saved when the lost save did land', async () => {
  let answer: unknown = LOST
  const { user, replies, writes } = editor('/invoices/i1', { 'PATCH /invoices/i1': () => answer })
  await user.type(await screen.findByLabelText('Their reference'), 'PO 7')
  await user.click(screen.getByRole('button', { name: 'Save draft' }))
  await screen.findByRole('alert')
  replies['GET /invoices/i1'] = { ...DRAFT, reference: 'PO 7', version: 'd2' }
  answer = new Refuse(409, 'stale', 'Changed.')
  await user.click(screen.getByRole('button', { name: 'Save draft' }))
  expect(await screen.findByText('Draft saved')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Reload' })).toBeNull()
  // The next change goes on top of the version that did land.
  answer = DRAFT
  await user.type(screen.getByLabelText('Their reference'), '1')
  await user.click(screen.getByRole('button', { name: 'Save draft' }))
  await waitFor(() => expect(writes()[2]?.body.version).toBe('d2'))
})

it('does the same for a customer, and still shows a real clash', async () => {
  const { user, replies } = editor('/customers/c1', { 'PATCH /customers/c1': new Refuse(409, 'stale', 'Changed.') })
  await user.click(await screen.findByRole('button', { name: 'Edit' }))
  await user.type(screen.getByLabelText('Phone'), '555 0101')
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  expect(await screen.findByRole('button', { name: 'Reload' })).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Reload' }))
  await user.click(await screen.findByRole('button', { name: 'Keep what I typed' }))
  replies['GET /customers/c1'] = { ...OWNER, address: { ...OWNER.address, phone: '555 0101' }, version: 'o2' }
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
})

it('asks before a half-written customer is closed', async () => {
  const ask = vi.spyOn(window, 'confirm').mockReturnValue(false)
  const { user } = editor('/customers')
  await user.click(await screen.findByRole('button', { name: 'New customer' }))
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(ask).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'New customer' }))
  await user.type(screen.getByLabelText('Name'), 'River')
  await user.keyboard('{Escape}')
  expect(ask).toHaveBeenCalledTimes(1)
  expect(screen.getByLabelText('Name')).toHaveValue('River')
})

it('does not take typing in a draft that the save on its way would lose', async () => {
  let answer = () => {}
  const { user } = editor('/invoices/i1', { 'PATCH /invoices/i1': () => new Promise((done) => (answer = () => done({ ...DRAFT, reference: 'PO 7', version: 'd9' }))) })
  await user.type(await screen.findByLabelText('Their reference'), 'PO 7')
  await user.click(screen.getByRole('button', { name: 'Save draft' }))
  await user.type(screen.getByLabelText('Their reference'), '99')
  expect(screen.getByLabelText('Their reference')).toHaveValue('PO 7')
  await act(async () => answer())
  await user.type(screen.getByLabelText('Their reference'), '9')
  expect(screen.getByLabelText('Their reference')).toHaveValue('PO 79')
})

it('refuses a year half typed on an invoice, on posting and on a payment', async () => {
  const half = { target: { value: '0026-03-02' } }
  const wrong = 'Enter all four digits of the year.'
  const invoice = editor('/invoices/i1')
  await screen.findByLabelText('Description, line 2')
  await invoice.user.click(screen.getByRole('button', { name: 'Post' }))
  const box = await screen.findByRole('dialog')
  fireEvent.change(within(box).getByLabelText('Date'), half)
  await invoice.user.click(within(box).getByRole('button', { name: 'Post' }))
  expect(await within(box).findByText(wrong)).toBeVisible()
  await invoice.user.click(within(box).getByRole('button', { name: 'Cancel' }))
  fireEvent.change(screen.getByLabelText('Date'), half)
  await invoice.user.click(screen.getByRole('button', { name: 'Save draft' }))
  expect(await screen.findByText(wrong)).toBeVisible()
  expect(invoice.writes()).toHaveLength(0)
  invoice.unmount()

  const paying = payment()
  await paying.user.type(await screen.findByLabelText('Amount (USD)'), '10')
  fireEvent.change(screen.getByLabelText('Date'), half)
  await paying.user.click(screen.getByRole('button', { name: 'Save payment' }))
  expect(await screen.findByText(wrong)).toBeVisible()
  expect(paying.writes()).toHaveLength(0)
})

it('says so when the invoice somebody came to pay has nothing left', async () => {
  editor('/payments/new?side=customer&owner=c1&document=i1')
  expect(await screen.findByText(/Nothing is left to pay on the invoice you came from/)).toBeVisible()
  expect(screen.getByLabelText('Amount (USD)')).toHaveValue('')
})

it('does not turn a payment into credit unseen when somebody else paid the invoice meanwhile', async () => {
  const { user, replies, client, writes } = editor('/payments/new?side=customer&owner=c1&document=i2', { 'POST /payments': PAID })
  await screen.findByLabelText('Pay 000002')
  replies['GET /customers/c1/open_items'] = { ...OPEN, documents: [OPEN.documents[1]] }
  await act(() => client.invalidateQueries())
  await waitFor(() => expect(screen.queryByLabelText('Pay 000002')).toBeNull())
  expect(screen.getByText(/will stay as credit/)).toHaveTextContent('100.00')
  await user.click(screen.getByRole('button', { name: 'Save payment' }))
  expect(await screen.findByText(/no longer open. Check this amount/)).toBeVisible()
  expect(writes()).toHaveLength(0)
  // Still possible, now that it has been seen.
  await user.click(screen.getByRole('button', { name: 'Save payment' }))
  await waitFor(() => expect(writes()[0]?.body).toMatchObject({ amount: '100.00', documents: [] }))
})

it('closes the question when the answer was lost but the invoice was posted', async () => {
  const { user, replies } = editor('/invoices/i1')
  replies['POST /invoices/i1/post'] = () => {
    replies['GET /invoices/i1'] = POSTED
    return LOST
  }
  await screen.findByLabelText('Description, line 2')
  await user.click(screen.getByRole('button', { name: 'Post' }))
  await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Post' }))
  expect(await screen.findByRole('link', { name: 'Receive payment' })).toBeVisible()
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('names the discount under a line, for screens too narrow for its column', async () => {
  editor('/invoices/i1', { 'GET /invoices/i1': POSTED })
  expect((await screen.findByText('Menus')).closest('td')).toHaveTextContent('10 at 12.50Discount 10%')
})

it('keeps what the customer reads apart from what is only for us', async () => {
  const { user, writes } = editor('/invoices/i1', { 'PATCH /invoices/i1': { ...DRAFT, printed_note: 'Pay within 30 days', notes: 'Slow payer' } })
  await user.type(await screen.findByLabelText('Printed on the invoice'), 'Pay within 30 days')
  await user.type(screen.getByLabelText('Internal, never printed'), 'Slow payer')
  await user.click(screen.getByRole('button', { name: 'Save draft' }))
  await waitFor(() => expect(writes()[0]?.body).toMatchObject({ printed_note: 'Pay within 30 days', notes: 'Slow payer' }))
})

it('says how to type an amount it cannot read, instead of asking for one', async () => {
  const { user, writes, unmount } = editor('/invoices/new?owner=c1')
  await user.click(await screen.findByLabelText('Description, line 1'))
  await user.keyboard('Menus{Tab}sales{Tab}{Tab}12,50{Tab}')
  await user.click(screen.getByRole('button', { name: 'Save draft' }))
  expect(await screen.findByText('Enter the price like 1,250.00, in USD.')).toBeVisible()
  expect(writes()).toHaveLength(0)
  unmount()
  const paying = payment()
  await paying.user.type(await screen.findByLabelText('Amount (USD)'), '\u20ac50')
  await paying.user.click(screen.getByRole('button', { name: 'Save payment' }))
  expect(await screen.findByText('Enter the amount like 1,250.00, in USD.')).toBeVisible()
  expect(paying.writes()).toHaveLength(0)
})

it('refuses a price typed as a quantity, and a discount larger than its line', async () => {
  const { user, writes } = editor('/invoices/new?owner=c1')
  await user.click(await screen.findByLabelText('Description, line 1'))
  await user.keyboard('Menus{Tab}sales{Tab}$3{Tab}10{Tab}99{Tab}')
  await user.click(screen.getByRole('button', { name: 'Save draft' }))
  expect(await screen.findByText('Enter the quantity as a number, such as 2.5.')).toBeVisible()
  await user.clear(screen.getByLabelText('Quantity, line 1'))
  await user.type(screen.getByLabelText('Quantity, line 1'), '3')
  await user.selectOptions(screen.getByLabelText('Discount in, line 1'), 'USD')
  await user.click(screen.getByRole('button', { name: 'Save draft' }))
  expect(await screen.findByText('The discount is more than the line itself.')).toBeVisible()
  expect(writes()).toHaveLength(0)
})

it('says a negative payment must be above zero', async () => {
  const { user, writes } = payment()
  await user.type(await screen.findByLabelText('Amount (USD)'), '-20')
  await user.click(screen.getByRole('button', { name: 'Save payment' }))
  expect(await screen.findByText('Enter an amount above zero.')).toBeVisible()
  expect(writes()).toHaveLength(0)
})

it('starts a new invoice with the note from the settings, and sends it even when emptied', async () => {
  const noted = { 'GET /settings': { company: {}, fiscal_year_start: '01-01', default_printed_note: 'Pay to our bank.', version: 's1' }, 'POST /invoices': DRAFT }
  const { user, writes } = editor('/invoices/new?owner=c1', noted)
  const note = await screen.findByLabelText('Printed on the invoice')
  expect(note).toHaveValue('Pay to our bank.')
  await user.clear(note)
  await user.click(screen.getByLabelText('Description, line 1'))
  await user.keyboard('Menus{Tab}sales{Tab}{Tab}5{Tab}')
  await user.click(screen.getByRole('button', { name: 'Save draft' }))
  await waitFor(() => expect(writes()).toHaveLength(1))
  expect(writes()[0]!.body.printed_note).toBe('')
})

it('leaves that note off credit notes', async () => {
  editor('/invoices/new?owner=c1&credit=true', { 'GET /settings': { company: {}, fiscal_year_start: '01-01', default_printed_note: 'Pay to our bank.', version: 's1' } })
  expect(await screen.findByLabelText('Printed on the credit note')).toHaveValue('')
})

it('does not take changes to a payment while it is being saved', async () => {
  const { user, writes } = payment({ 'POST /payments': () => new Promise(() => {}) })
  const amount = await screen.findByLabelText('Amount (USD)')
  await user.type(amount, '20')
  await user.click(screen.getByRole('button', { name: 'Save payment' }))
  await waitFor(() => expect(writes()).toHaveLength(1))
  expect(amount).toBeDisabled()
})

it('says why an invoice cannot be posted when the account for its currency is missing', async () => {
  const { user } = editor('/invoices/i1', { 'POST /invoices/i1/post': new Refuse(422, 'invalid', 'Add a receivable account in EUR first.', 'account_id') })
  await user.click(await screen.findByRole('button', { name: 'Post' }))
  await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Post' }))
  expect(await screen.findByText('Add a receivable account in EUR first.')).toBeVisible()
})

it.each([['wide', false], ['phone', true]])('names the currency of a payment that is not in the book\'s own, on a %s screen', async (_name, phone) => {
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: phone && query.includes('max-width'), addEventListener() {}, removeEventListener() {} }))
  const euro = { ...PAID, id: 'p2', owner_id: 'c2', owner_name: 'Atelier Nord', currency: 'EUR', amount: '200.00', unused: '30.00' }
  editor('/payments', { 'GET /payments': page([euro, PAID]) })
  expect(await screen.findByText('200.00')).toHaveTextContent('200.00EUR')
  expect(screen.getByText('120.00')).toHaveTextContent(/^120\.00$/)
})

it.each(['customer', 'vendor'] as const)('names the currency in the activity and credit of a %s in another currency', async (side) => {
  const owner = { ...(side === 'customer' ? OWNER : VENDOR), currency: 'EUR' }
  const path = `/${side}s/${owner.id}`
  editor(path, {
    [`GET ${path}/open_items`]: { owner, documents: [], credits: [{ kind: 'payment', id: 'p9', number: '', date: '2026-03-09', account_id: 'ar', available: '30.00' }] },
    [`GET ${path}/activity`]: page([{ kind: 'payment', id: 'p9', transaction_id: 'p9', date: '2026-03-09', due_date: null, number: '', amount: '-200.00', running_balance: '45.00' }]),
  })
  const activity = await screen.findByRole('region', { name: 'Activity' })
  expect(await within(activity).findByText(/200\.00/)).toHaveTextContent(/200\.00EUR$/)
  expect(within(activity).getByText('45.00')).toHaveTextContent('45.00EUR')
  expect(within(screen.getByRole('region', { name: 'Unused credit' })).getByText('30.00')).toHaveTextContent('30.00EUR')
})

it('names the currency of an account to reconcile that is not in the book\'s own', async () => {
  editor('/reconcile', { 'GET /reconciliations': page([]) })
  const list = await screen.findByRole('table', { name: 'Accounts to reconcile' })
  const euros = within(list).getByRole('row', { name: /Euro account/ })
  expect(euros).toHaveTextContent('0.00EUR')
  expect(within(list).getByRole('row', { name: /Checking/ })).not.toHaveTextContent('USD')
})
