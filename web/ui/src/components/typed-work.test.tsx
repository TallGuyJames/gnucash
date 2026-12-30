import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { CHECKING, EUROS, LOST, PAPER, Refuse, renderApp, rowOf } from '@/test/app'
import type { Transaction } from '@/lib/types'

type App = ReturnType<typeof renderApp>
const register = `/accounts/${CHECKING.id}`
const field = (name: string | RegExp) => screen.getByRole<HTMLInputElement>('textbox', { name })
const POST = 'POST /transactions'

async function fillQuickEntry(app: App, amount: string) {
  await app.user.type(await screen.findByRole('combobox', { name: 'Other account' }), 'off sup{Enter}')
  await app.user.type(field('Payment'), amount)
}

/** Enter in a field, with the focus still there. user-event cannot do that for a field outside its form. */
const enter = () => fireEvent.submit(document.getElementById('quick-entry')!)

/** An answer that arrives only when the test says so. */
function held(result: unknown) {
  let answer = () => {}
  const reply = () => new Promise((resolve) => (answer = () => resolve(result)))
  return { reply, arrive: () => act(async () => answer()) }
}

const OTHER: Transaction = {
  ...PAPER, id: 'b'.repeat(32), description: 'Stamps',
  splits: PAPER.splits.map((s, i) => ({ ...s, id: `${i}`.repeat(32) })),
}
const twoRows = { [`GET ${register}/register`]: { items: [rowOf(PAPER), rowOf(OTHER)], next_cursor: null } }

describe('quick entry', () => {
  it('leaves nothing of the last amount in the next row', async () => {
    const app = renderApp(register, { replies: { [POST]: PAPER } })
    await fillQuickEntry(app, '42.1')
    enter()
    await screen.findByText('Transaction added')
    await waitFor(() => expect(screen.getByLabelText('Date')).toHaveFocus())
    expect(field('Payment')).toHaveValue('')
  })

  it('does not take typing that the save on its way would lose', async () => {
    const slow = held(PAPER)
    const app = renderApp(register, { replies: { [POST]: slow.reply } })
    await fillQuickEntry(app, '5')
    enter()
    await waitFor(() => expect(app.writes()).toHaveLength(1))
    await app.user.type(field('Payment'), '99')
    expect(field('Payment')).toHaveValue('5')
    await slow.arrive()
    await waitFor(() => expect(field('Payment')).toHaveValue(''))
  })

  it('keeps what was typed while another row is open', async () => {
    const app = renderApp(register)
    await fillQuickEntry(app, '9')
    await app.user.click(screen.getByRole('button', { name: 'Paper and toner' }))
    expect(screen.queryByRole('button', { name: 'Add' })).not.toBeInTheDocument()
    await app.user.click(await screen.findByRole('button', { name: 'Cancel' }))
    expect(field('Payment')).toHaveValue('9.00')
  })

  it('refuses the sign of another currency', async () => {
    const app = renderApp(register)
    await fillQuickEntry(app, '€12')
    enter()
    expect(await screen.findByRole('alert')).toHaveTextContent('Enter an amount')
    expect(field('Payment')).toHaveValue('€12')
    expect(app.writes()).toHaveLength(0)
  })
})

describe('an open editor', () => {
  it('asks before another row replaces typed changes', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const app = renderApp(register, { replies: twoRows })
    await app.user.click(await screen.findByRole('button', { name: 'Paper and toner' }))
    await app.user.type(field('Memo, line 1'), 'typed')
    await app.user.click(screen.getByRole('button', { name: 'Stamps' }))
    expect(confirm).toHaveBeenCalledTimes(1)
    expect(field('Memo, line 1')).toHaveValue('typed')

    confirm.mockReturnValue(true)
    await app.user.click(screen.getByRole('button', { name: 'Stamps' }))
    expect(field('Memo, line 1')).toHaveValue('')
  })

  it('opens another row without asking when nothing was typed', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const app = renderApp(register, { replies: twoRows })
    await app.user.click(await screen.findByRole('button', { name: 'Paper and toner' }))
    await app.user.click(screen.getByRole('button', { name: 'Stamps' }))
    expect(confirm).not.toHaveBeenCalled()
    expect(field('Description')).toHaveValue('Stamps')
  })

  it('asks for the other currency again when the value changes', async () => {
    const abroad: Transaction = {
      ...PAPER,
      splits: [
        { ...PAPER.splits[0]!, account_id: EUROS.id, account_name: EUROS.full_name, value: '110.00', amount: '100.00' },
        { ...PAPER.splits[1]!, value: '-110.00', amount: '-110.00' },
      ],
    }
    const url = `/transactions/${PAPER.id}`
    const app = renderApp(url, { replies: { [`GET ${url}`]: abroad, [`PATCH ${url}`]: abroad } })
    const euros = () => field('Amount in EUR, line 1')
    await screen.findByRole('form', { name: 'Edit transaction' })
    // Passing through the field changes nothing.
    await app.user.click(field('Debit, line 1'))
    await app.user.tab()
    expect(euros()).toHaveValue('100.00')
    for (const name of ['Debit, line 1', 'Credit, line 2']) {
      await app.user.clear(field(name))
      await app.user.type(field(name), '220')
    }
    expect(euros()).toHaveValue('')
    await app.user.click(screen.getByRole('button', { name: 'Save changes' }))
    expect(screen.getByText('Enter the amount in EUR.')).toBeInTheDocument()
    expect(app.writes()).toHaveLength(0)
    await app.user.type(euros(), '200')
    await app.user.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(app.writes()).toHaveLength(1))
    expect(app.writes()[0]!.body.splits).toMatchObject([{ value: '220.00', amount: '200.00' }, { value: '-220.00', amount: '-220.00' }])
  })
})

describe('signed out', () => {
  it('offers to sign in again, keeps what was typed, and goes away once a request gets through', async () => {
    const app = renderApp(register, { replies: { [POST]: new Refuse(401, 'signed_out', '') } })
    await fillQuickEntry(app, '8')
    enter()
    const link = await screen.findByRole('link', { name: 'Sign in again' })
    expect(link).toHaveAttribute('target', '_blank')
    expect(field('Payment')).toHaveValue('8')
    app.replies[POST] = PAPER
    await app.user.click(screen.getByRole('button', { name: 'Add' }))
    await waitFor(() => expect(link).not.toBeInTheDocument())
  })
})

describe('leaving, empty and lost saves', () => {
  const edit = async (replies = {}) => {
    const app = renderApp(register, { replies })
    await app.user.click(await screen.findByRole('button', { name: 'Paper and toner' }))
    await app.user.type(field('Description'), ' and ink')
    return app
  }

  it('asks once before Cancel throws away changes, and not when there are none', async () => {
    const ask = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true)
    const app = await edit()
    await app.user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(field('Description')).toHaveValue('Paper and toner and ink')
    await app.user.click(screen.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('form', { name: 'Edit transaction' })).not.toBeInTheDocument())
    expect(ask).toHaveBeenCalledTimes(2)
    await app.user.click(screen.getByRole('button', { name: 'Paper and toner' }))
    await app.user.click(await screen.findByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('form', { name: 'Edit transaction' })).not.toBeInTheDocument())
    expect(ask).toHaveBeenCalledTimes(2)
  })

  it('refuses a new entry of zero, in the row and in the full editor', async () => {
    const app = renderApp(register)
    await fillQuickEntry(app, '0')
    enter()
    expect(await screen.findByText('Enter an amount above zero.')).toBeVisible()
    await app.user.click(screen.getByRole('button', { name: 'Split' }))
    await app.user.click(await screen.findByRole('button', { name: 'Add transaction' }))
    expect(await screen.findByText('Enter an amount. Every line is zero.')).toBeVisible()
    expect(app.writes()).toHaveLength(0)
  })

  it('still edits an entry that is already zero', async () => {
    const zero = { ...PAPER, splits: PAPER.splits.map((s) => ({ ...s, value: '0.00', amount: '0.00' })) }
    const app = await edit({ [`GET ${register}/register`]: { items: [rowOf(zero)], next_cursor: null }, [`PATCH /transactions/${PAPER.id}`]: zero })
    await app.user.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(app.writes()).toHaveLength(1))
  })

  const retry = async (now: Transaction) => {
    let answer: unknown = LOST
    const app = await edit({ [`PATCH /transactions/${PAPER.id}`]: () => answer, [`GET /transactions/${PAPER.id}`]: now })
    await app.user.click(screen.getByRole('button', { name: 'Save changes' }))
    await screen.findByRole('alert')
    answer = new Refuse(409, 'stale', 'Changed.')
    await app.user.click(screen.getByRole('button', { name: 'Save changes' }))
  }

  it('takes a retry as saved when the lost save did land', async () => {
    await retry({ ...PAPER, description: 'Paper and toner and ink', version: 'v2' })
    expect(await screen.findByText('Changes saved')).toBeVisible()
    expect(screen.queryByText(/someone else|somebody else/i)).not.toBeInTheDocument()
  })

  it('still reports a clash when the record says something else', async () => {
    await retry({ ...PAPER, description: 'Theirs', version: 'v2' })
    expect(await screen.findByRole('button', { name: 'Reload' })).toBeVisible()
    // Taken as saved, the editor would have closed.
    expect(screen.getByRole('form', { name: 'Edit transaction' })).toBeVisible()
  })
})
