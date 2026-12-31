import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { CHECKING, LOST, PAPER, Refuse, renderApp } from '@/test/app'

const PLANNING = ['Scheduled', 'Budgets', 'Investments', 'Prices']
const menu = async () => within(await screen.findByRole('navigation', { name: 'Main' })).getAllByRole('link').map((a) => a.textContent)

describe('what each role sees', () => {
  it('viewer: reads everything, changes nothing', async () => {
    const app = renderApp('/accounts', { role: 'viewer' })
    await screen.findByRole('link', { name: 'Checking' })
    expect(await menu()).toEqual(['Overview', 'Accounts', 'Search', 'Reports', 'Customers', 'Quotes', 'Invoices', 'Payments', 'Vendors', 'Bills', ...PLANNING])
    expect(screen.queryByRole('button', { name: /New account|Actions for/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'New transaction' })).not.toBeInTheDocument()

    await app.user.click(screen.getByRole('link', { name: 'Checking' }))
    await app.user.click(await screen.findByRole('button', { name: 'Paper and toner' }))
    expect(await screen.findByRole('table', { name: 'Lines of this transaction' })).toBeInTheDocument()
    for (const name of ['Add', 'Split', 'Save changes', 'Void', 'Delete', 'Edit account']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
  })

  it('viewer: cannot reach entry or admin screens by address', async () => {
    renderApp('/transactions/new', { role: 'viewer' })
    expect(await screen.findByText(/You can look at this book, but not change it/)).toBeInTheDocument()
    expect(screen.queryByRole('form', { name: 'New transaction' })).not.toBeInTheDocument()
  })

  it('editor: can edit, but sees no admin screens and asks for no admin data', async () => {
    const app = renderApp('/users', { role: 'editor' })
    expect(await screen.findByText('Only admins can see this.')).toBeInTheDocument()
    expect(await menu()).toEqual(['Overview', 'Accounts', 'Search', 'Reconcile', 'Import', 'Reports', 'Customers', 'Quotes', 'Invoices', 'Payments', 'Vendors', 'Bills', ...PLANNING])
    expect(app.calls.some((c) => c.path === '/users')).toBe(false)
  })

  it('admin: gets the admin screens', async () => {
    renderApp('/users', { role: 'admin', replies: { 'GET /users': { items: [{ email: 'pat@example.com', role: 'admin' }], next_cursor: null } } })
    expect(await screen.findByRole('combobox', { name: 'Role for pat@example.com' })).toHaveValue('admin')
    expect(await menu()).toEqual(['Overview', 'Accounts', 'Search', 'Reconcile', 'Import', 'Reports', 'Customers', 'Quotes', 'Invoices', 'Payments', 'Vendors', 'Bills', ...PLANNING, 'People', 'History', 'Whole book', 'Settings'])
  })
})

describe('which business this is', () => {
  it('shows its name and colour, and names it in the tab', async () => {
    renderApp('/accounts', { me: { instance_name: 'Second Company', accent: '#f2c200' } })
    expect((await screen.findAllByText('Second Company')).length).toBeGreaterThan(0)
    await waitFor(() => expect(document.title).toBe('Accounts – Second Company'))
    expect(document.documentElement.style.getPropertyValue('--accent')).toBe('#f2c200')
    expect(document.documentElement.style.getPropertyValue('--accent-ink')).toBe('#000000')
  })
})

describe('accounts', () => {
  it('sends only the changed fields with the version, and survives a clash', async () => {
    const theirs = { ...CHECKING, name: 'Main checking', version: 'a1b' }
    const app = renderApp('/accounts', {
      replies: {
        [`PATCH /accounts/${CHECKING.id}`]: ({ body }: { body: { version: string } }) =>
          body.version === 'a1b' ? theirs : new Refuse(409, 'stale', 'Someone else changed this.'),
        [`GET /accounts/${CHECKING.id}`]: theirs,
      },
    })
    await app.user.click(await screen.findByRole('button', { name: 'Actions for Checking' }))
    await app.user.click(await screen.findByRole('menuitem', { name: 'Edit or move' }))
    const dialog = await screen.findByRole('dialog', { name: 'Edit Checking' })
    await app.user.type(within(dialog).getByLabelText('Code'), '1000')
    await app.user.click(within(dialog).getByRole('button', { name: 'Save changes' }))
    await app.user.click(await within(dialog).findByRole('button', { name: 'Reload' }))
    await app.user.click(await within(dialog).findByRole('button', { name: 'Keep what I typed' }))
    expect(within(dialog).getByLabelText('Code')).toHaveValue('1000')
    expect(app.writes()[0]!.body).toEqual({ code: '1000', version: 'a1' })
  })

  it('shows why an account cannot be deleted', async () => {
    const app = renderApp('/accounts', {
      replies: { [`DELETE /accounts/${CHECKING.id}`]: new Refuse(409, 'conflict', 'This account has transactions. Hide it instead.') },
    })
    await app.user.click(await screen.findByRole('button', { name: 'Actions for Checking' }))
    await app.user.click(await screen.findByRole('menuitem', { name: 'Delete' }))
    await app.user.click(await screen.findByRole('button', { name: 'Delete account' }))
    expect(await screen.findByText('This account has transactions. Hide it instead.')).toBeInTheDocument()
  })
})

it('never guesses a currency for a new transaction', async () => {
  const app = renderApp('/transactions/new', { me: { currency: null } })
  expect(await screen.findByText(/the currency of this book is not known yet/)).toBeInTheDocument()
  expect(screen.queryByRole('form', { name: 'New transaction' })).not.toBeInTheDocument()
  app.replies['GET /me'] = { email: 'pat@example.com', role: 'editor', instance_name: 'Example Trading', currency: 'CAD' }
  await app.user.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByRole('form', { name: 'New transaction' })).toBeInTheDocument()
})

describe('overview', () => {
  it('shows unused credit as its own figure, only when there is some', async () => {
    renderApp('/', { replies: { 'GET /dashboard': { currency: 'USD', cash: '900.00', receivables: '150.00', customer_credit: '35.00', vendor_credit: '0.00', recent: [PAPER] } } })
    expect((await screen.findByText('Unused customer credit')).parentElement).toHaveTextContent('35.00')
    expect(screen.queryByText('Unused vendor credit')).not.toBeInTheDocument()
  })

  it('hides figures the server does not have, and shows what is owed as positive', async () => {
    renderApp('/', { replies: { 'GET /dashboard': { currency: 'USD', cash: '900.00', payables: '250.00', payables_overdue: '40.00', receivables_overdue: '0.00', recent: [PAPER] } } })
    expect((await screen.findByText('We owe vendors')).parentElement).toHaveTextContent('We owe vendors250.00')
    expect(screen.getByRole('link', { name: '40.00 overdue' })).toHaveAttribute('href', '/bills?status=overdue')
    expect(screen.queryByText('Customers owe us')).not.toBeInTheDocument()
  })
  it('shows profit or loss, and never a guessed total', async () => {
    const period = { date_from: '2026-03-01', date_to: '2026-03-09', income: '100.00', expense: '130.00', net: '-30.00' }
    renderApp('/', { replies: { 'GET /dashboard': { currency: 'USD', cash: null, month: period, fiscal_year: { ...period, expense: '20.00', net: '80.00' }, recent: [PAPER] } } })
    expect((await screen.findByText('Loss')).parentElement).toHaveTextContent('30.00')
    expect(screen.getByText('Profit').parentElement).toHaveTextContent('Profit80.00')
    expect(screen.getByText('Cash').parentElement).toHaveTextContent('Needs an exchange rate')
  })
  it('works without a dashboard at all', async () => {
    renderApp('/')
    expect(await screen.findByRole('link', { name: 'Paper and toner' })).toBeInTheDocument()
    expect(screen.queryByText('Where things stand')).not.toBeInTheDocument()
  })
})

it('explains a missing invitation instead of offering a retry', async () => {
  renderApp('/', { replies: { 'GET /me': new Refuse(403, 'no_access', 'No access.') } })
  expect(await screen.findByText('You do not have access to this book')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument()
})

it('offers a retry when the server cannot be reached', async () => {
  const app = renderApp('/', { replies: { 'GET /me': LOST } })
  expect(await screen.findByText(/Could not reach the server/)).toBeInTheDocument()
  app.replies['GET /me'] = { email: 'pat@example.com', role: 'viewer', instance_name: 'Example Trading' }
  await app.user.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByRole('heading', { name: 'Overview' })).toBeInTheDocument()
})
