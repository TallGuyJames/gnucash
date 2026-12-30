import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { Budget } from '@/lib/budgets'
import type { Occurrence, Scheduled } from '@/lib/scheduled'
import { ACCOUNTS, account, CHECKING, Refuse, RENT, renderApp, SALES } from '@/test/app'

const list = (items: unknown[], extra = {}) => ({ items, next_cursor: null, ...extra })
const splits = [
  { account_id: RENT.id, account_name: 'Expenses:Rent', memo: '', action: '', value: '1200.00' },
  { account_id: CHECKING.id, account_name: 'Assets:Checking', memo: '', action: '', value: '-1200.00' },
]
const rent: Scheduled = {
  id: 'e'.repeat(32), name: 'Rent', frequency: 'monthly', interval: 1, days: null, weekend: 'keep', start_date: '2026-01-01', end_date: null, count: null,
  enabled: true, auto_create: false, create_days_before: 0, remind_days_before: 0, description: '', num: '', notes: '', currency: 'USD', splits,
  schedule_text: 'Monthly', last_date: null, next_date: '2026-01-01', remaining: null, problem: null, version: 's1',
}
const due = (date: string): Occurrence => ({
  scheduled_id: rent.id, name: 'Rent', date, number: 1, due: true, auto_create: false, description: '', currency: 'USD', splits, problem: null,
})

describe('scheduled', () => {
  const replies = {
    'GET /scheduled': list([rent]), 'GET /scheduled/due': list([due('2026-01-01'), due('2026-02-01')]), 'GET /scheduled/upcoming': list([]),
    'POST /scheduled/process': { transactions: [], posted: 1, skipped: 0 },
  }
  it('posts the oldest and leaves the rest', async () => {
    const app = renderApp('/scheduled', { replies })
    await app.user.selectOptions(await screen.findByRole('combobox', { name: 'What to do with Rent on 2026-02-01' }), 'later')
    await app.user.click(screen.getByRole('button', { name: 'Post 1' }))
    expect(await screen.findByText('1 posted')).toBeInTheDocument()
    expect(app.writes()[0]!.body).toEqual({ items: [{ scheduled_id: rent.id, date: '2026-01-01', action: 'post' }], request_id: expect.any(String) })
  })
  it('gives a viewer nothing to press', async () => {
    renderApp('/scheduled', { replies, role: 'viewer' })
    expect(await screen.findByRole('table', { name: 'Ready to post' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Post|Actions for/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'New schedule' })).not.toBeInTheDocument()
  })
  it('previews with the choices made, and saves only the change', async () => {
    const app = renderApp(`/scheduled/${rent.id}`, {
      replies: {
        ...replies, [`GET /scheduled/${rent.id}`]: rent, 'GET /scheduled/preview': { schedule_text: '', dates: ['2026-01-02', '2026-02-02'] },
        [`PATCH /scheduled/${rent.id}`]: { ...rent, weekend: 'after' },
      },
    })
    await app.user.selectOptions(await screen.findByLabelText('If it falls on a weekend'), 'after')
    expect(screen.getByText('Every month on the 1st. On a weekend, the Monday after')).toBeInTheDocument()
    expect(await screen.findByText('Fri, Jan 2, 2026')).toBeInTheDocument()
    await waitFor(() => expect(app.calls.filter((c) => c.path === '/scheduled/preview').at(-1)!.params.get('weekend')).toBe('after'))
    await app.user.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(app.router.state.location.pathname).toBe('/scheduled'))
    expect(app.writes()[0]!.body).toEqual({ weekend: 'after', version: 's1' })
  })
})

it('does not take changes to a schedule while it is being saved', async () => {
  const app = renderApp(`/scheduled/${rent.id}`, {
    replies: {
      [`GET /scheduled/${rent.id}`]: rent, 'GET /scheduled/preview': { schedule_text: '', dates: [] },
      [`PATCH /scheduled/${rent.id}`]: () => new Promise(() => {}),
    },
  })
  const name = await screen.findByLabelText('Name')
  await app.user.type(name, ' of the shop')
  await app.user.click(screen.getByRole('button', { name: 'Save changes' }))
  await waitFor(() => expect(app.writes()).toHaveLength(1))
  expect(name).toBeDisabled()
})

it('deletes from a list, and after a refusal tries again with the newer version', async () => {
  let version = 's1'
  const app = renderApp('/scheduled', {
    replies: {
      'GET /scheduled': () => list([{ ...rent, version }]), 'GET /scheduled/due': list([]), 'GET /scheduled/upcoming': list([]),
      [`DELETE /scheduled/${rent.id}`]: ({ params }: { params: URLSearchParams }) => {
        version = 's2'
        return params.get('version') === 's2' ? { id: rent.id, deleted: true } : new Refuse(409, 'stale', 'Someone else changed this.')
      },
    },
  })
  const remove = async () => {
    await app.user.click(await screen.findByRole('button', { name: 'Actions for Rent' }))
    await app.user.click(await screen.findByRole('menuitem', { name: 'Delete' }))
    await app.user.click(await screen.findByRole('button', { name: 'Delete schedule' }))
  }
  await remove()
  expect(await screen.findByText(/Someone else changed this first/)).toBeInTheDocument()
  await app.user.click(screen.getByRole('button', { name: 'Cancel' }))
  await remove()
  expect(await screen.findByText('Rent deleted')).toBeInTheDocument()
  expect(app.writes().map((w) => w.params.get('version'))).toEqual(['s1', 's2'])
})

it('keeps the refusal on screen when the only schedule is already gone', async () => {
  let there = true
  const app = renderApp('/scheduled', {
    replies: {
      'GET /scheduled': () => list(there ? [rent] : []), 'GET /scheduled/due': list([]), 'GET /scheduled/upcoming': list([]),
      [`DELETE /scheduled/${rent.id}`]: () => {
        there = false
        return new Refuse(404, 'not_found', 'Not found.')
      },
    },
  })
  await app.user.click(await screen.findByRole('button', { name: 'Actions for Rent' }))
  await app.user.click(await screen.findByRole('menuitem', { name: 'Delete' }))
  await app.user.click(await screen.findByRole('button', { name: 'Delete schedule' }))
  expect(await screen.findByText('Nothing is scheduled yet')).toBeInTheDocument()
  expect(screen.getByText(/This is no longer here/)).toBeInTheDocument()
})

describe('budget grid', () => {
  const id = 'b'.repeat(32)
  const plan = (version: string, january: string): Budget => ({
    id, name: 'Plan', description: '', frequency: 'monthly', start_date: '2026-01-01', end_date: '2026-02-28', periods: 2, version,
    period_dates: [{ start: '2026-01-01', end: '2026-01-31' }, { start: '2026-02-01', end: '2026-02-28' }],
    amounts: [{ account_id: SALES.id, account_name: 'Income:Sales', amounts: [january, null] }],
  })
  it('moves by keyboard, copies across, and survives a clash', async () => {
    let tries = 0
    const app = renderApp(`/budgets/${id}`, {
      replies: {
        [`GET /budgets/${id}`]: () => (tries ? plan('v2', '-700.00') : plan('v1', '-500.00')),
        [`PUT /budgets/${id}/amounts`]: () => (tries++ ? plan('v3', '-700.00') : new Refuse(409, 'stale', 'Someone else changed this.')),
      },
    })
    const sales = await screen.findByRole('textbox', { name: 'Sales, Jan 26' })
    expect(sales).toHaveValue('500.00')
    await app.user.click(screen.getByRole('textbox', { name: 'Office supplies, Jan 26' }))
    await app.user.keyboard('80{Enter}900')
    expect(screen.getByRole('textbox', { name: 'Rent, Jan 26' })).toHaveValue('900')
    expect(screen.getByRole('textbox', { name: 'Office supplies, Jan 26' })).toHaveValue('80.00')
    await app.user.click(screen.getByRole('button', { name: 'Actions for Rent' }))
    await app.user.click(await screen.findByRole('menuitem', { name: 'Copy 900.00 to every period' }))
    await app.user.click(screen.getByRole('button', { name: 'Save amounts' }))
    await app.user.click(await screen.findByRole('button', { name: 'Reload' }))
    await app.user.click(await screen.findByRole('button', { name: 'Keep what I typed' }))
    expect(screen.getByRole('textbox', { name: 'Sales, Jan 26' })).toHaveValue('700.00')
    await app.user.click(screen.getByRole('button', { name: 'Save amounts' }))
    expect(await screen.findByText('Budget saved')).toBeInTheDocument()
    expect(app.writes()[1]!.body).toEqual({
      version: 'v2',
      amounts: [
        { account_id: ACCOUNTS[3]!.id, period: 0, amount: '80.00' }, { account_id: RENT.id, period: 0, amount: '900.00' },
        { account_id: RENT.id, period: 1, amount: '900.00' },
      ],
    })
  })

  it('keeps what is typed while a save is on its way', async () => {
    let answer = () => {}
    const app = renderApp(`/budgets/${id}`, {
      replies: {
        [`GET /budgets/${id}`]: () => (app.writes().length ? plan('v2', '-700.00') : plan('v1', '-500.00')),
        [`PUT /budgets/${id}/amounts`]: () => new Promise((resolve) => (answer = () => resolve(plan('v2', '-700.00')))),
      },
    })
    const january = await screen.findByRole('textbox', { name: 'Sales, Jan 26' })
    await app.user.clear(january)
    await app.user.type(january, '700')
    await app.user.click(screen.getByRole('button', { name: 'Save amounts' }))
    await app.user.type(screen.getByRole('textbox', { name: 'Sales, Feb 26' }), '800')
    answer()
    expect(await screen.findByText('Budget saved')).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Sales, Feb 26' })).toHaveValue('800')
    await app.user.click(screen.getByRole('button', { name: 'Save amounts' }))
    await waitFor(() => expect(app.writes()).toHaveLength(2))
    expect(app.writes()[1]!.body).toEqual({ version: 'v2', amounts: [{ account_id: SALES.id, period: 1, amount: '-800.00' }] })
  })
})

describe('investments', () => {
  const acme = account(20, 'ACME', 'STOCK', { full_name: 'Assets:ACME', currency: 'NYSE::ACME' })
  const gains = account(21, 'Capital gains', 'INCOME')
  const holding = {
    account_id: acme.id, account_name: acme.full_name, security: 'NYSE::ACME', symbol: 'ACME', name: 'Acme Corp', quantity: '10.0000', currency: 'USD',
    cost: '100.00', price: null, value: null, unrealised_gain: null, price_outdated: false, needs_gains: false,
  }
  it('says which shares go first, and puts a refusal on its field', async () => {
    const app = renderApp('/investments', {
      replies: {
        'GET /accounts': list([...ACCOUNTS, acme, gains]), 'GET /investments/gains': list([]),
        'GET /investments/holdings': list([holding], { totals: [{ currency: 'USD', cost: '100.00', value: null, unrealised_gain: null }] }),
        'POST /investments/sell': new Refuse(409, 'conflict', 'You only have 10 shares.', 'shares'),
      },
    })
    await app.user.click(await screen.findByRole('button', { name: 'Actions for ACME' }))
    await app.user.click(await screen.findByRole('menuitem', { name: 'Sell' }))
    const dialog = within(await screen.findByRole('dialog', { name: 'Sell shares' }))
    expect(dialog.getByText(/The oldest shares are sold first.*the last one goes first.*Capital that was returned to you is not counted/)).toBeInTheDocument()
    expect(screen.getByText(/is not counted in these gains/)).toBeInTheDocument()
    await app.user.type(dialog.getByLabelText('Shares of ACME'), '20')
    await app.user.type(dialog.getByLabelText('Price per share, USD'), '15')
    await app.user.type(dialog.getByLabelText('Paid into'), 'Checking{Enter}')
    await app.user.type(dialog.getByLabelText('Gain or loss goes to'), 'Capital{Enter}')
    await app.user.click(dialog.getByRole('button', { name: 'Record sale' }))
    expect(await dialog.findByText('You only have 10 shares.')).toBeInTheDocument()
    expect(app.writes()[0]!.body).toMatchObject({ account_id: acme.id, shares: '20', price: '15', cash_account_id: CHECKING.id, gain_account_id: gains.id })
  })

  it('asks for an account before working out gains', async () => {
    const app = renderApp('/investments', {
      replies: {
        'GET /accounts': list([...ACCOUNTS, acme, gains]), 'GET /investments/gains': list([]),
        'GET /investments/holdings': list([{ ...holding, cost: null, needs_gains: true }], { totals: [] }),
      },
    })
    await app.user.click(await screen.findByRole('button', { name: 'Actions for ACME' }))
    await app.user.click(await screen.findByRole('menuitem', { name: 'Work out missing gains' }))
    await app.user.click(await screen.findByRole('button', { name: 'Work out gains' }))
    expect(await screen.findByText('Choose an account.')).toBeInTheDocument()
    expect(app.writes()).toHaveLength(0)
  })
})
