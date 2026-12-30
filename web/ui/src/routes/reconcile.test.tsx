import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { ReconcileItem, ReconcileView } from '@/lib/bank'
import { add, subtract } from '@/lib/money'
import { account, ACCOUNTS, CHECKING, LOST, Refuse, renderApp, SUPPLIES, type Call } from '@/test/app'

const item = (n: number, amount: string, description: string): ReconcileItem => ({
  split_id: `${n}`.padStart(32, '0'), transaction_id: `${n}`.padStart(32, 'f'), date: `2026-03-0${n}`, num: '', description, memo: '',
  transfer_label: 'Income:Sales', amount, cleared: false,
})
const CARD = account(9, 'Card', 'CREDIT', { full_name: 'Liabilities:Card' })

/** Enough of the server to tick against: starts at 500.00, statement says 545.50. */
function server(id = CHECKING.id, draft = true) {
  const view = (): ReconcileView => {
    const cleared = add('500.00', ...state.items.filter((i) => i.cleared).map((i) => i.amount))
    return {
      account_id: id, last_date: '2026-02-28', statement_date: '2026-03-31', starting_balance: '500.00', ending_balance: '545.50', cleared_balance: cleared,
      difference: subtract('545.50', cleared), items: state.items.map((i) => ({ ...i })), version: `v${state.version}`, started_by: 'pat@example.com',
      started_at: '', updated_by: 'pat@example.com', updated_at: '',
    }
  }
  const state = { open: draft, version: 1, items: [item(1, '60.00', 'Deposit'), item(2, '-14.50', 'Coffee'), item(3, '-99.00', 'Not on it')] }
  const base = `/accounts/${id}`
  return {
    state,
    replies: {
      'GET /accounts': { items: [...ACCOUNTS, CARD], next_cursor: null },
      [`GET ${base}/reconcile`]: () => (state.open ? view() : new Refuse(404, 'not_found', 'None.')),
      [`GET ${base}/reconciliations`]: () => ({
        items: state.open ? [{ statement_date: '2026-02-28', count: 4, change: '500.00', reconciled_balance: '500.00', by: null, at: null }] : [],
        last_date: '2026-02-28', version: 'h1',
      }),
      [`POST ${base}/reconcile`]: () => ((state.open = true), view()),
      [`POST ${base}/reconcile/marks`]: ({ body }: Call) => {
        for (const i of state.items) if ((body.split_ids as string[]).includes(i.split_id)) i.cleared = body.cleared as boolean
        state.version++
        return view()
      },
      [`POST ${base}/reconcile/finish`]: () => ((state.open = false), { count: 2 }),
      'GET /reconciliations/open': { items: [], next_cursor: null },
    },
  }
}

describe('ticking', () => {
  it('works from the keyboard alone, and can only be finished at zero', async () => {
    const { replies } = server()
    const app = renderApp(`/reconcile/${CHECKING.id}`, { replies })
    const first = await screen.findByRole('checkbox', { name: /Deposit/ })
    expect(first).toHaveFocus()
    const finish = screen.getByRole('button', { name: 'Finish' })
    expect(finish).toBeDisabled()
    expect(within(screen.getByRole('region', { name: 'Totals' })).getByRole('status')).toHaveTextContent('45.50')

    await app.user.keyboard('{Enter}')
    expect(screen.getByRole('checkbox', { name: /Coffee/ })).toHaveFocus()
    await app.user.keyboard(' ')
    await waitFor(() => expect(finish).toBeEnabled())
    expect(screen.getByRole('checkbox', { name: /Not on it/ })).not.toBeChecked()
    expect(app.writes().every((c) => c.path.endsWith('/marks') && c.body.cleared === true)).toBe(true)

    await app.user.keyboard('{End}')
    expect(screen.getByRole('checkbox', { name: /Not on it/ })).toHaveFocus()
    await app.user.tab()
    await app.user.tab()
    expect(finish).toHaveFocus()
    await app.user.keyboard('{Enter}')
    expect(await screen.findByRole('button', { name: 'Start' })).toBeInTheDocument()
    expect(app.writes().at(-1)!.body).toEqual({ version: 'v3' })
  })

  it('says that finishing again is safe when the answer is lost', async () => {
    const { replies, state } = server()
    state.items.slice(0, 2).forEach((i) => (i.cleared = true))
    const path = `POST /accounts/${CHECKING.id}/reconcile/finish`
    const app = renderApp(`/reconcile/${CHECKING.id}`, { replies: { ...replies, [path]: LOST } })
    await app.user.click(await screen.findByRole('button', { name: 'Finish' }))
    expect(await screen.findByText(/Press Finish again. Nothing is done twice/)).toBeInTheDocument()
    app.replies[path] = replies[path]
    await app.user.click(screen.getByRole('button', { name: 'Finish' }))
    expect(await screen.findByRole('button', { name: 'Start' })).toBeInTheDocument()
  })

  it('keeps a tick that could not be saved, and does not offer to finish on it', async () => {
    const { replies, state } = server()
    state.items[0]!.cleared = true
    const path = `POST /accounts/${CHECKING.id}/reconcile/marks`
    const app = renderApp(`/reconcile/${CHECKING.id}`, { replies: { ...replies, [path]: new Refuse(503, 'busy', 'The book is busy.') } })
    const coffee = await screen.findByRole('checkbox', { name: /Coffee/ })
    await app.user.click(coffee)
    expect(await screen.findByText(/Your last ticks are not saved/)).toHaveTextContent('The book is busy.')
    expect(coffee).toBeChecked()
    expect(screen.getByRole('button', { name: 'Finish' })).toBeDisabled()
    app.replies[path] = replies[path]
    await app.user.click(screen.getByRole('button', { name: 'Save again' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Finish' })).toBeEnabled())
  })

  it('says so when nothing adds up, and ticks nothing', async () => {
    const { replies } = server()
    const app = renderApp(`/reconcile/${CHECKING.id}`, { replies: { ...replies, [`POST /accounts/${CHECKING.id}/reconcile/suggest`]: { split_ids: null } } })
    await app.user.click(await screen.findByRole('button', { name: 'Match for me' }))
    expect(await screen.findByText(/No single set of transactions was found/)).toBeInTheDocument()
    expect(app.writes()).toHaveLength(1)
  })

  it('adds a fee with the sign of money out', async () => {
    const { replies } = server()
    const path = `POST /accounts/${CHECKING.id}/reconcile/entry`
    const app = renderApp(`/reconcile/${CHECKING.id}`, { replies: { ...replies, [path]: replies[`GET /accounts/${CHECKING.id}/reconcile`] } })
    await app.user.click(await screen.findByRole('button', { name: 'Add interest or a fee' }))
    const dialog = within(await screen.findByRole('dialog'))
    await app.user.type(dialog.getByLabelText('Description'), 'Monthly fee')
    await app.user.type(dialog.getByLabelText('Amount'), '15')
    await app.user.type(dialog.getByLabelText('Account'), 'office{Enter}')
    await app.user.click(dialog.getByRole('button', { name: 'Add and tick' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(app.writes()[0]!.body).toMatchObject({ amount: '-15.00', account_id: SUPPLIES.id, date: '2026-03-31', description: 'Monthly fee' })
  })
})

it('starts a card statement with the balance owed, in the engine’s sign', async () => {
  const { replies } = server(CARD.id, false)
  const app = renderApp(`/reconcile/${CARD.id}`, { replies })
  await app.user.click(await screen.findByRole('button', { name: 'Start' }))
  expect(await screen.findByText(/Enter the balance printed/)).toBeInTheDocument()
  expect(app.writes()).toHaveLength(0)
  await app.user.type(screen.getByLabelText('Balance owed on the statement'), '1,250.00{Enter}')
  await screen.findByRole('button', { name: 'Finish' })
  expect(app.writes()[0]!.body).toEqual({ statement_date: '2026-03-31', ending_balance: '-1250.00' })
  expect(screen.getByRole('columnheader', { name: 'Charge' })).toBeInTheDocument()
})

describe('undo', () => {
  const path = `POST /accounts/${CHECKING.id}/reconciliations/undo`
  it('shows the server’s own warning before anything happens', async () => {
    const { replies } = server()
    const reply = ({ body }: Call) => (body.confirm ? {} : new Refuse(409, 'conflict', 'This takes back February.', 'confirm'))
    const app = renderApp(`/reconcile/${CHECKING.id}`, { role: 'admin', replies: { ...replies, [path]: reply } })
    await app.user.click(await screen.findByRole('button', { name: 'Undo' }))
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent('This takes back February.')
    expect(app.writes()).toHaveLength(1)
    await app.user.click(within(dialog).getByRole('button', { name: 'Undo reconciliation' }))
    await waitFor(() => expect(app.writes().at(-1)!.body).toEqual({ statement_date: '2026-02-28', version: 'h1', confirm: true }))
  })
  it('is not offered to an editor', async () => {
    renderApp(`/reconcile/${CHECKING.id}`, { replies: server().replies })
    await screen.findByRole('table', { name: /Past reconciliations/ })
    expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument()
  })
})

it('shows a viewer the past but nothing to change', async () => {
  const app = renderApp(`/reconcile/${CHECKING.id}`, { role: 'viewer', replies: server().replies })
  expect(await screen.findByRole('table', { name: /Past reconciliations/ })).toBeInTheDocument()
  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
  expect(app.writes()).toHaveLength(0)
})
