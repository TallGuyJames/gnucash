import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

import { account, CHECKING, LOST, OWED, Refuse, renderApp } from '@/test/app'

const COMPANY = { name: '', address: '', contact: '', phone: '', fax: '', email: '', website: '', tax_id: '' }
const SETTINGS = { company: COMPANY, fiscal_year_start: '01-01', default_printed_note: '', version: 's1' }
const NONE = { items: [], next_cursor: null }
const CARD = account(8, 'Card', 'CREDIT', { full_name: 'Liabilities:Card' })
const CHARTS = {
  items: [
    { id: 'business', title: 'Business', short_description: 'Full list.', description: '', accounts: [{ full_name: 'Assets', type: 'ASSET' }] },
    { id: 'small', title: 'Small', short_description: 'Short list.', description: '', accounts: [{ full_name: 'Assets', type: 'ASSET' }] },
  ],
}
const base = {
  'GET /accounts': NONE, 'GET /book': { currency: 'USD', read_only: false, account_count: 0 }, 'GET /setup/charts': CHARTS, 'GET /settings': SETTINGS,
  'GET /currencies': { items: [{ code: 'USD', name: 'US Dollar', fraction: 100 }, { code: 'CAD', name: 'Canadian Dollar', fraction: 100 }] },
}

it('takes an admin of an empty book to setup', async () => {
  renderApp('/', { role: 'admin', replies: base })
  expect(await screen.findByRole('heading', { name: 'Set up this book' })).toBeVisible()
})

it('keeps an editor out of setup', async () => {
  renderApp('/setup', { role: 'editor', replies: base })
  await waitFor(() => expect(screen.getByRole('main')).toHaveTextContent(/admin/i))
  expect(screen.queryByRole('radio')).toBeNull()
})

it('adds the chosen chart in the chosen currency', async () => {
  const { user, writes } = renderApp('/setup', { role: 'admin', replies: { ...base, 'POST /setup/chart': NONE } })
  await user.click(await screen.findByRole('radio', { name: /Small/ }))
  await user.selectOptions(await screen.findByLabelText('Main currency'), 'CAD')
  await user.click(screen.getByRole('button', { name: 'Add these accounts' }))
  expect(await screen.findByLabelText('Company name')).toBeVisible()
  expect(writes()[0]!.body).toMatchObject({ chart: 'small', currency: 'CAD', request_id: expect.any(String) })
})

it('looks for the accounts when the answer is lost, and carries on if they are there', async () => {
  const { user, replies, writes } = renderApp('/setup', { role: 'admin', replies: base })
  replies['POST /setup/chart'] = () => {
    replies['GET /accounts'] = { items: [CHECKING], next_cursor: null }
    return LOST
  }
  await user.click(await screen.findByRole('button', { name: 'Add these accounts' }))
  expect(await screen.findByLabelText('Company name')).toBeVisible()
  expect(writes()).toHaveLength(1)
})

it('starts the opening balances on the fiscal year just saved', async () => {
  const saved = { company: { ...COMPANY, name: 'Example Trading' }, fiscal_year_start: '02-01', version: 's2' }
  const { user, replies, writes } = renderApp('/setup?step=company', {
    role: 'admin', replies: { ...base, 'GET /accounts': { items: [CHECKING], next_cursor: null } },
  })
  replies['PATCH /settings'] = () => (replies['GET /settings'] = saved)
  await user.type(await screen.findByLabelText('Company name'), 'Example Trading')
  await user.selectOptions(screen.getByLabelText('Month'), '02')
  await user.click(screen.getByRole('button', { name: 'Save and continue' }))
  expect((await screen.findByLabelText<HTMLInputElement>('Balances as of')).value).toMatch(/-02-01$/)
  expect(writes()[0]!.body).toEqual({ version: 's1', company: { name: 'Example Trading' }, fiscal_year_start: '02-01' })
})

const balances = (extra = {}) =>
  renderApp('/setup?step=balances', { role: 'admin', replies: { ...base, 'GET /accounts': { items: [CHECKING, CARD, OWED], next_cursor: null }, ...extra } })

it('sends what is owed as a negative amount and leaves out empty rows', async () => {
  const { user, writes } = balances({ 'POST /setup/opening_balances': NONE })
  await user.type(await screen.findByLabelText('Assets:Checking'), '1,500.25')
  await user.type(screen.getByLabelText(/Liabilities:Card/), '200')
  expect(screen.queryByLabelText(/Accounts receivable/)).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Save opening balances' }))
  expect(await screen.findByText('This book is ready')).toBeVisible()
  expect(writes()[0]!.body.balances).toEqual([{ account_id: CHECKING.id, amount: '1500.25' }, { account_id: CARD.id, amount: '-200.00' }])
})

it('puts a refused balance on its own row, and uses the same request id for a repeat', async () => {
  let answer: unknown = new Refuse(409, 'conflict', 'This account already has an opening balance.', 'balances.0.account_id')
  const { user, writes } = balances({ 'POST /setup/opening_balances': () => answer })
  await user.type(await screen.findByLabelText(/Liabilities:Card/), '200')
  await user.click(screen.getByRole('button', { name: 'Save opening balances' }))
  expect(await screen.findByText('This account already has an opening balance.')).toBeVisible()
  expect(screen.getByLabelText(/Liabilities:Card/)).toBeInvalid()
  answer = LOST
  await user.click(screen.getByRole('button', { name: 'Save opening balances' }))
  expect(await screen.findByText(/nothing will be entered twice/)).toBeVisible()
  expect(writes()[1]!.body.request_id).toBe(writes()[0]!.body.request_id)
})

it('keeps only my own changes when somebody else saved the settings first', async () => {
  const theirs = { ...SETTINGS, company: { ...COMPANY, contact: 'Sam' }, version: 's2' }
  const { user, replies, writes } = renderApp('/settings', { role: 'admin', replies: { ...base, 'PATCH /settings': new Refuse(409, 'stale', 'Changed.', null) } })
  await user.type(await screen.findByLabelText('Phone'), '555 0100')
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  replies['GET /settings'] = theirs
  await user.click(await screen.findByRole('button', { name: 'Reload' }))
  await user.click(await screen.findByRole('button', { name: 'Keep what I typed' }))
  expect(screen.getByLabelText('Contact person')).toHaveValue('Sam')
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  await waitFor(() => expect(writes()).toHaveLength(2))
  expect(writes()[1]!.body).toEqual({ version: 's2', company: { phone: '555 0100' } })
})

it('closes a period, then still saves the company form without a clash', async () => {
  const open = { ...SETTINGS, closed_through: null }
  const { user, replies, writes } = renderApp('/settings', { role: 'admin', replies: { ...base, 'GET /settings': open } })
  replies['PATCH /settings'] = () => (replies['GET /settings'] = { ...open, closed_through: '2025-12-31', version: 's2' })
  await user.type(await screen.findByLabelText('Phone'), '555 0100')
  await user.click(screen.getByRole('button', { name: 'Close a period' }))
  await user.type(screen.getByLabelText('Closed through'), '2999-01-01')
  await user.click(screen.getByRole('button', { name: 'Close period' }))
  expect(screen.getByText('This date cannot be after today.')).toBeVisible()
  await user.clear(screen.getByLabelText('Closed through'))
  await user.type(screen.getByLabelText('Closed through'), '2025-12-31')
  await user.click(screen.getByRole('button', { name: 'Close period' }))
  expect(await screen.findByText(/^Closed through/)).toHaveTextContent('2025')
  expect(writes()[0]!.body).toEqual({ version: 's1', closed_through: '2025-12-31' })
  expect(screen.getByLabelText('Phone')).toHaveValue('555 0100')
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  await waitFor(() => expect(writes()[1]?.body).toEqual({ version: 's2', company: { phone: '555 0100' } }))
})

it('opens every period again', async () => {
  const closed = { ...SETTINGS, closed_through: '2025-12-31' }
  const { user, writes } = renderApp('/settings', { role: 'admin', replies: { ...base, 'GET /settings': closed, 'PATCH /settings': { ...closed, closed_through: null } } })
  await user.click(await screen.findByRole('button', { name: 'Open all periods' }))
  await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Open all periods' }))
  await waitFor(() => expect(writes()[0]?.body).toEqual({ version: 's1', closed_through: null }))
})

it('refuses a balance in another currency, and a year half typed', async () => {
  const { user, writes } = balances()
  await user.type(await screen.findByLabelText('Assets:Checking'), '\u20ac12')
  await user.click(screen.getByRole('button', { name: 'Save opening balances' }))
  expect(await screen.findByText(/Enter an amount in USD/)).toBeVisible()
  await user.clear(screen.getByLabelText('Assets:Checking'))
  await user.type(screen.getByLabelText('Assets:Checking'), '12')
  fireEvent.change(screen.getByLabelText('Balances as of'), { target: { value: '0026-07-01' } })
  await user.click(screen.getByRole('button', { name: 'Save opening balances' }))
  expect(await screen.findByText('Enter all four digits of the year.')).toBeVisible()
  expect(writes()).toHaveLength(0)
})

it('shows what an account already holds, so that a balance is not entered again', async () => {
  balances()
  expect(await screen.findByText(/Holds/)).toHaveTextContent('Holds 900.00 now')
})

it('asks before company details that were typed are skipped', async () => {
  const ask = vi.spyOn(window, 'confirm').mockReturnValue(false)
  const { user, router } = renderApp('/setup?step=company', { role: 'admin', replies: base })
  await user.type(await screen.findByLabelText('Company name'), 'Example')
  await user.click(screen.getByRole('button', { name: 'Skip for now' }))
  await waitFor(() => expect(ask).toHaveBeenCalledTimes(1))
  expect(screen.getByLabelText('Company name')).toHaveValue('Example')
  ask.mockReturnValue(true)
  await user.click(screen.getByRole('button', { name: 'Skip for now' }))
  await waitFor(() => expect(router.state.location.search).toEqual({ step: 'balances' }))
})

it('leads an admin back to a setup that was left halfway', async () => {
  const started = { ...base, 'GET /accounts': { items: [CHECKING], next_cursor: null }, 'GET /book': { ...base['GET /book'], account_count: 1 }, 'GET /search': NONE }
  const { unmount } = renderApp('/', { role: 'admin', replies: started })
  expect(await screen.findByRole('link', { name: 'Enter opening balances' })).toHaveAttribute('href', '/setup?step=balances')
  unmount()
  renderApp('/settings', { role: 'admin', replies: started })
  expect(await screen.findByRole('link', { name: 'Open setup' })).toHaveAttribute('href', '/setup')
})

it('sends one change when the button is pressed twice in the same moment', async () => {
  const { user, writes } = renderApp('/settings', { role: 'admin', replies: { ...base, 'PATCH /settings': { ...SETTINGS, version: 's2' } } })
  await user.type(await screen.findByLabelText('Phone'), '5')
  const form = screen.getByRole('form', { name: 'Company details' })
  act(() => {
    fireEvent.submit(form)
    fireEvent.submit(form)
  })
  expect(await screen.findByText('Company details saved')).toBeVisible()
  expect(writes()).toHaveLength(1)
  // The same thing again later is a new change.
  await user.type(screen.getByLabelText('Phone'), '5')
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  await waitFor(() => expect(writes()).toHaveLength(2))
})

it('locks a dialog while it saves, keeps what was typed when that fails, and gives the keyboard back', async () => {
  let answer: (value: unknown) => void = () => {}
  const { user, writes, replies } = renderApp('/settings', { role: 'admin', replies: { ...base, 'PATCH /settings': () => new Promise((resolve) => (answer = resolve)) } })
  await user.click(await screen.findByRole('button', { name: 'Add note' }))
  const field = screen.getByLabelText('Printed on the invoice')
  await user.type(field, 'Pay to our bank.')
  await user.click(screen.getByRole('button', { name: 'Save note' }))
  await waitFor(() => expect(field).toBeDisabled())
  await user.type(field, ' Thanks.')
  await act(async () => answer(new Refuse(422, 'invalid', 'That note is too long.', 'default_printed_note')))
  expect(await screen.findByText('That note is too long.')).toBeVisible()
  expect(field).toBeEnabled()
  expect(field).toHaveValue('Pay to our bank.')
  replies['PATCH /settings'] = replies['GET /settings'] = { ...SETTINGS, default_printed_note: 'Pay to our bank.', version: 's2' }
  await user.click(screen.getByRole('button', { name: 'Save note' }))
  expect(await screen.findByText('Note saved')).toBeVisible()
  expect(screen.getByText('Pay to our bank.')).toBeVisible()
  expect(writes()[1]!.body).toEqual({ version: 's1', default_printed_note: 'Pay to our bank.' })
})

it('puts the keyboard back in the field after a save by Enter that failed', async () => {
  let answer: (value: unknown) => void = () => {}
  const { user } = renderApp('/settings', { role: 'admin', replies: { ...base, 'GET /settings': { ...SETTINGS, closed_through: null }, 'PATCH /settings': () => new Promise((resolve) => (answer = resolve)) } })
  await user.click(await screen.findByRole('button', { name: 'Close a period' }))
  const field = screen.getByLabelText('Closed through')
  fireEvent.change(field, { target: { value: '2026-01-31' } })
  field.focus()
  fireEvent.submit(field.closest('form')!)
  await waitFor(() => expect(field).toBeDisabled())
  // Browsers take the keyboard away from a locked field. jsdom does not.
  field.blur()
  await act(async () => answer(new Refuse(503, 'unavailable', 'Busy. Try again.')))
  await screen.findByText('Busy. Try again.')
  expect(field).toHaveFocus()
})
