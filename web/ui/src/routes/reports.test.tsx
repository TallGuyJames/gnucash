import { screen, waitFor } from '@testing-library/react'
import { expect, it } from 'vitest'

import { CHECKING, Refuse, renderApp } from '@/test/app'

const option = (id: string, label: string, type: string, extra = {}) => ({ id, label, type, required: false, default: null, choices: [], help: '', ...extra })
const REPORTS = {
  items: [
    {
      id: 'income_statement', title: 'Profit and loss', description: 'Income and expenses.', group: 'Financial statements',
      options: [
        option('start', 'From', 'date', { default: '2026-01-01' }), option('end', 'To', 'date', { default: '2026-12-30' }),
        option('accounts', 'Accounts', 'accounts', { default: [] }), option('show_zero', 'Show zero balances', 'bool', { default: false }),
      ],
    },
    { id: 'reconcile_report', title: 'Reconciliation', description: 'One account.', group: 'Accountant', options: [option('account', 'Account', 'account', { required: true })] },
    { id: 'customer_report', title: 'Customer statement', description: 'One customer.', group: 'Customers', options: [option('customer', 'Customer', 'customer', { required: true })] },
  ],
  next_cursor: null,
}
const URL = '/api/v1/reports/pages/abc'
const base = { 'GET /reports': REPORTS, 'POST /reports/income_statement/run': { id: 'abc', url: URL } }
const show = async () => screen.findByRole('button', { name: 'Show report' })

it('lets a viewer pick a report, choose options and see it in a sandbox without scripts', async () => {
  const { user, writes } = renderApp('/reports', { role: 'viewer', replies: base })
  await user.click(await screen.findByRole('link', { name: /Profit and loss/ }))
  await user.click(await screen.findByLabelText('Show zero balances'))
  await user.click(await show())
  const frame = await screen.findByTitle('Profit and loss')
  expect(frame).toHaveAttribute('src', URL)
  expect(frame.getAttribute('sandbox')).toBe('allow-same-origin allow-modals')
  // Empty options are left out, so the report uses its own default.
  expect(writes()).toHaveLength(1)
  expect(writes()[0]!.body).toEqual({ options: { start: '2026-01-01', end: '2026-12-30', show_zero: true } })
})

it('does not run until asked, and asks for what is required', async () => {
  const { user, writes } = renderApp('/reports/reconcile_report', { replies: { ...base, 'POST /reports/reconcile_report/run': { id: 'abc', url: URL } } })
  await user.click(await show())
  expect(await screen.findByText('Choose an account.')).toBeVisible()
  expect(writes()).toHaveLength(0)
  await user.type(screen.getByLabelText('Account'), 'checking')
  await user.tab()
  expect(screen.queryByText('Choose an account.')).toBeNull()
  await user.click(await show())
  await waitFor(() => expect(writes()[0]?.body).toEqual({ options: { account: CHECKING.id } }))
})

it('says when the server is busy, and tries again on request', async () => {
  let busy = true
  const { user } = renderApp('/reports/income_statement', {
    replies: { ...base, 'POST /reports/income_statement/run': () => (busy ? new Refuse(503, 'unavailable', 'Other reports are still running.') : { id: 'abc', url: URL }) },
  })
  await user.click(await show())
  expect(await screen.findByText(/Other reports are still running/)).toBeVisible()
  expect(screen.queryByTitle('Profit and loss')).toBeNull()
  busy = false
  await user.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByTitle('Profit and loss')).toBeInTheDocument()
})

it('puts a refused option next to its field', async () => {
  const { user } = renderApp('/reports/income_statement', {
    replies: { ...base, 'POST /reports/income_statement/run': new Refuse(422, 'invalid', 'The end is before the start.', 'end') },
  })
  await user.click(await show())
  await waitFor(() => expect(screen.getByLabelText('To')).toHaveAccessibleDescription('The end is before the start.'))
})

it('says there are no customers yet instead of showing an empty list', async () => {
  renderApp('/reports/customer_report', { replies: base })
  expect(await screen.findByText('There are no customers in this book yet.')).toBeVisible()
})
