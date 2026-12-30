import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { CHECKING, LOST, PAPER, Refuse, RENT, renderApp, rowOf, SALES, SUPPLIES } from '@/test/app'

type App = ReturnType<typeof renderApp>
const box = (name: string | RegExp) => screen.findByRole('combobox', { name })
const field = (name: string | RegExp) => screen.getByRole<HTMLInputElement>('textbox', { name })

async function pick(app: App, name: string, typed: string) {
  await app.user.click(await box(name))
  await app.user.clear(await box(name))
  await app.user.type(await box(name), `${typed}{Enter}`)
}
async function put(app: App, name: string, text: string) {
  await app.user.clear(field(name))
  await app.user.type(field(name), text)
}

const register = `/accounts/${CHECKING.id}`
const URL = `/transactions/${PAPER.id}`
async function openPaper(app: App) {
  await app.user.click(await screen.findByRole('button', { name: 'Paper and toner' }))
  await screen.findByRole('form', { name: 'Edit transaction' })
}

describe('a new transaction', () => {
  it('shows what is left, blocks saving until zero, and sends exact strings', async () => {
    const app = renderApp('/transactions/new', { replies: { 'POST /transactions': PAPER } })
    await pick(app, 'Account, line 1', 'sales')
    await put(app, 'Credit, line 1', '1,000.10')
    const save = screen.getByRole('button', { name: 'Add transaction' })
    expect(screen.getByText(/Out of balance by/)).toHaveTextContent('Out of balance by 1,000.10 USD. Add debits.')
    expect(save).toBeDisabled()

    // The next account offers the whole remainder; a smaller amount leaves the rest open.
    await pick(app, 'Account, line 2', 'checking')
    expect(field('Debit, line 2')).toHaveValue('1000.10')
    await put(app, 'Debit, line 2', '900')
    expect(save).toBeDisabled()
    await pick(app, 'Account, line 3', 'off sup')
    expect(field('Debit, line 3')).toHaveValue('100.10')
    await put(app, 'Debit, line 3', '100.09')
    expect(screen.getByText(/Out of balance by/)).toHaveTextContent('0.01')
    expect(save).toBeDisabled()
    await pick(app, 'Account, line 4', 'rent')
    expect(field('Debit, line 4')).toHaveValue('0.01')
    expect(screen.getByText('In balance')).toBeInTheDocument()

    await app.user.click(save)
    await waitFor(() => expect(app.writes()).toHaveLength(1))
    const { body } = app.writes()[0]!
    expect(body.request_id).toMatch(/^[0-9a-f-]{36}$/)
    expect((body.splits as { account_id: string; value: string }[]).map((s) => [s.account_id, s.value])).toEqual([
      [SALES.id, '-1000.10'], [CHECKING.id, '900.00'], [SUPPLIES.id, '100.09'], [RENT.id, '0.01'],
    ])
  })

  it('goes out of balance again when a line is removed', async () => {
    const app = renderApp('/transactions/new')
    await pick(app, 'Account, line 1', 'sales')
    await put(app, 'Credit, line 1', '5')
    await pick(app, 'Account, line 2', 'checking')
    expect(screen.getByRole('button', { name: 'Add transaction' })).toBeEnabled()
    await app.user.click(screen.getByRole('button', { name: 'Remove line 2' }))
    expect(screen.getByRole('button', { name: 'Add transaction' })).toBeDisabled()
  })

  it('marks a line without an account and sends nothing', async () => {
    const app = renderApp('/transactions/new')
    await box('Account, line 1')
    await put(app, 'Debit, line 1', '5')
    await put(app, 'Credit, line 2', '5')
    await app.user.click(screen.getByRole('button', { name: 'Add transaction' }))
    expect(screen.getAllByText('Choose an account.')).toHaveLength(2)
    expect(await box('Account, line 1')).toHaveAttribute('aria-invalid', 'true')
    expect(app.writes()).toHaveLength(0)
  })

  it('reuses the request id after a lost answer, and only for the same content', async () => {
    let fail = true
    const app = renderApp('/transactions/new', { replies: { 'POST /transactions': () => (fail ? LOST : PAPER) } })
    await pick(app, 'Account, line 1', 'sales')
    await put(app, 'Credit, line 1', '5')
    await pick(app, 'Account, line 2', 'checking')
    const save = screen.getByRole('button', { name: 'Add transaction' })
    await app.user.click(save)
    expect(await screen.findByText(/it will not be entered twice/)).toBeInTheDocument()
    expect(field('Credit, line 1')).toHaveValue('5.00')
    await app.user.type(field('Description'), 'Cash sale')
    await app.user.click(save)
    await waitFor(() => expect(app.writes()).toHaveLength(2))
    fail = false
    await waitFor(() => expect(save).toBeEnabled())
    await app.user.click(save)
    await waitFor(() => expect(app.writes()).toHaveLength(3))
    const [first, second, third] = app.writes().map((c) => c.body.request_id)
    expect(second).not.toBe(first)
    expect(third).toBe(second)
  })

  it('puts a refusal from the server on the line it is about', async () => {
    const refusal = new Refuse(422, 'invalid', 'Use an invoice for this account.', 'splits.1.account_id')
    const app = renderApp('/transactions/new', { replies: { 'POST /transactions': refusal } })
    await pick(app, 'Account, line 1', 'sales')
    await put(app, 'Credit, line 1', '5')
    await pick(app, 'Account, line 2', 'checking')
    await app.user.click(screen.getByRole('button', { name: 'Add transaction' }))
    await waitFor(async () => expect(await box('Account, line 2')).toHaveAttribute('aria-invalid', 'true'))
    expect(await box('Account, line 1')).not.toHaveAttribute('aria-invalid')
  })
})

describe('someone else saved first', () => {
  const theirs = { ...PAPER, description: 'Toner only', version: 'v2' }
  const stale = new Refuse(409, 'stale', 'Someone else changed this.')

  async function clash() {
    const app = renderApp(register, {
      replies: { [`PATCH ${URL}`]: ({ body }: { body: { version: string } }) => (body.version === 'v2' ? PAPER : stale), [`GET ${URL}`]: theirs },
    })
    await openPaper(app)
    await put(app, 'Description', 'Paper, my words')
    await app.user.click(screen.getByRole('button', { name: 'Save changes' }))
    expect(await screen.findByText(/Someone else changed this. Reload to see their version/)).toBeInTheDocument()
    return app
  }

  it('keeps what was typed and shows theirs beside it', async () => {
    const app = await clash()
    expect(field('Description')).toHaveValue('Paper, my words')
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled()
    await app.user.click(screen.getByRole('button', { name: 'Reload' }))
    expect(await screen.findByText('Toner only')).toBeInTheDocument()
    expect(field('Description')).toHaveValue('Paper, my words')
  })

  it('saves mine over the new version only after I choose to', async () => {
    const app = await clash()
    await app.user.click(screen.getByRole('button', { name: 'Reload' }))
    await app.user.click(await screen.findByRole('button', { name: 'Keep what I typed' }))
    expect(app.writes()).toHaveLength(1)
    await app.user.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(app.writes()).toHaveLength(2))
    expect(app.writes()[1]!.body).toMatchObject({ version: 'v2', description: 'Paper, my words' })
  })

  it('can take theirs instead', async () => {
    const app = await clash()
    await app.user.click(screen.getByRole('button', { name: 'Reload' }))
    await app.user.click(await screen.findByRole('button', { name: 'Use their version' }))
    expect(field('Description')).toHaveValue('Toner only')
  })

  it('says so when they deleted it, and still keeps the text', async () => {
    const app = await clash()
    app.replies[`GET ${URL}`] = new Refuse(404, 'not_found', 'Not found.')
    await app.user.click(screen.getByRole('button', { name: 'Reload' }))
    expect(await screen.findByText(/Someone else deleted this/)).toBeInTheDocument()
    expect(field('Description')).toHaveValue('Paper, my words')
  })
})

describe('reconciled, void and delete', () => {
  const reconciled = { ...PAPER, splits: PAPER.splits.map((s) => ({ ...s, reconcile: 'y' as const })) }
  const list = (t: typeof PAPER) => ({ [`GET ${register}/register`]: { items: [rowOf(t)], next_cursor: null } })

  it('warns at once, asks when the engine objects, and only then confirms', async () => {
    const refusal = new Refuse(409, 'conflict', 'This changes a reconciled split.', 'confirm_reconciled')
    const app = renderApp(register, {
      replies: { ...list(reconciled), [`PATCH ${URL}`]: ({ body }: { body: Record<string, unknown> }) => (body.confirm_reconciled ? reconciled : refusal) },
    })
    await openPaper(app)
    expect(screen.getByText(/has been reconciled against a statement/)).toBeInTheDocument()
    await put(app, 'Debit, line 1', '90')
    await put(app, 'Credit, line 2', '90')
    await app.user.click(screen.getByRole('button', { name: 'Save changes' }))
    const dialog = await screen.findByRole('dialog', { name: 'Change a reconciled transaction?' })
    expect(app.writes()[0]!.body).not.toHaveProperty('confirm_reconciled')
    await app.user.click(within(dialog).getByRole('button', { name: 'Change it anyway' }))
    await waitFor(() => expect(app.writes()).toHaveLength(2))
    expect(app.writes()[1]!.body.confirm_reconciled).toBe(true)
  })

  it('needs a reason to void', async () => {
    const app = renderApp(register, { replies: { [`POST ${URL}/void`]: { ...PAPER, void: true, void_reason: 'Entered twice' } } })
    await openPaper(app)
    await app.user.click(screen.getByRole('button', { name: 'Void' }))
    const dialog = await screen.findByRole('dialog')
    await app.user.click(within(dialog).getByRole('button', { name: 'Void transaction' }))
    expect(app.writes()).toHaveLength(0)
    await app.user.type(within(dialog).getByLabelText('Reason'), 'Entered twice')
    await app.user.click(within(dialog).getByRole('button', { name: 'Void transaction' }))
    await waitFor(() => expect(app.writes()[0]?.body).toEqual({ version: 'v1', reason: 'Entered twice' }))
  })

  it('asks before deleting and sends the version', async () => {
    const app = renderApp(register, { replies: { [`DELETE ${URL}`]: { id: PAPER.id, deleted: true } } })
    await openPaper(app)
    await app.user.click(screen.getByRole('button', { name: 'Delete' }))
    expect(app.writes()).toHaveLength(0)
    await app.user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete transaction' }))
    await waitFor(() => expect(app.writes()[0]?.params.get('version')).toBe('v1'))
    await waitFor(() => expect(screen.queryByRole('form', { name: 'Edit transaction' })).not.toBeInTheDocument())
  })

  it('locks a transaction that belongs to an invoice', async () => {
    const app = renderApp(register, { replies: list({ ...PAPER, read_only_reason: 'Generated from an invoice.' }) })
    await app.user.click(await screen.findByRole('button', { name: 'Paper and toner' }))
    expect(await screen.findByText('Generated from an invoice.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save changes' })).not.toBeInTheDocument()
  })
})

describe('quick entry in the register', () => {
  it('adds with the keyboard alone, in the right direction', async () => {
    const app = renderApp(register, { replies: { 'POST /transactions': PAPER } })
    const description = await screen.findByRole('combobox', { name: 'Description' })
    await app.user.click(description)
    await app.user.keyboard('March rent{Tab}rent{Tab}{Tab}1200{Tab}{Enter}') // Enter on the Add button: user-event cannot submit from a field outside its form.
    await waitFor(() => expect(app.writes()).toHaveLength(1))
    expect(app.writes()[0]!.body).toMatchObject({
      description: 'March rent', currency: 'USD',
      splits: [{ account_id: CHECKING.id, value: '-1200.00' }, { account_id: RENT.id, value: '1200.00' }],
    })
    await waitFor(() => expect(description).toHaveValue(''))
  })

  it('remembers the account used last time for the same description', async () => {
    const app = renderApp(register)
    await app.user.click(await screen.findByRole('combobox', { name: 'Description' }))
    await app.user.keyboard('paper and toner{Tab}')
    expect(await box('Other account')).toHaveValue(SUPPLIES.full_name)
  })

  it('carries everything typed into the split editor', async () => {
    const app = renderApp(register)
    await app.user.click(await screen.findByRole('combobox', { name: 'Description' }))
    await app.user.keyboard('Shared bill{Tab}rent{Tab}{Tab}80')
    await app.user.click(screen.getByRole('button', { name: 'Split' }))
    const form = await screen.findByRole('form', { name: 'New transaction' })
    expect(within(form).getByLabelText('Description')).toHaveValue('Shared bill')
    expect(field('Credit, line 1')).toHaveValue('80.00')
    expect(await box('Account, line 2')).toHaveValue(RENT.full_name)
  })
})

describe('account picker', () => {
  it('leaves the account alone when opened by a click and closed with Enter', async () => {
    const app = renderApp(register)
    await openPaper(app)
    await app.user.click(await box('Account, line 1'))
    expect(await screen.findByRole('listbox')).toBeInTheDocument()
    await app.user.keyboard('{Escape}')
    expect(await box('Account, line 1')).toHaveValue(SUPPLIES.full_name)
  })
  it('does not offer grouping accounts or customer balances', async () => {
    const app = renderApp('/transactions/new')
    await app.user.click(await box('Account, line 1'))
    const offered = (await screen.findAllByRole('option')).map((o) => o.textContent)
    expect(offered.some((o) => o?.startsWith('Expenses:Rent'))).toBe(true)
    expect(offered.some((o) => o?.includes('receivable'))).toBe(false)
    expect(offered.some((o) => /^Expenses(?!:)/.test(o ?? ''))).toBe(false)
  })
  it('clears the choice and marks the field when nothing matches', async () => {
    const app = renderApp('/transactions/new')
    await app.user.type(await box('Account, line 1'), 'nonsense{Tab}')
    expect(await box('Account, line 1')).toHaveAttribute('aria-invalid', 'true')
    expect(await box('Account, line 1')).toHaveValue('nonsense')
  })
})

it('puts a refused date on the date, such as one in a closed period', async () => {
  const app = renderApp('/transactions/new', { replies: { 'POST /transactions': new Refuse(409, 'conflict', 'The book is closed through 2026-03-31. Use a later date.', 'date') } })
  await pick(app, 'Account, line 1', 'sales')
  await put(app, 'Debit, line 1', '5')
  await pick(app, 'Account, line 2', 'checking')
  await app.user.click(screen.getByRole('button', { name: 'Add transaction' }))
  expect(await screen.findByText(/The book is closed through/)).toBeVisible()
  expect(screen.getByLabelText('Date')).toBeInvalid()
})
