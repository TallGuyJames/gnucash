import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { ImportDraft, ImportRow } from '@/lib/bank'
import { CHECKING, LOST, Refuse, RENT, renderApp, SUPPLIES, type Call } from '@/test/app'

const ID = 'd'.repeat(32)
const row = (n: number, extra: Partial<ImportRow> = {}): ImportRow => ({
  row: n, date: `2026-03-0${n + 1}`, amount: '-10.00', description: `Shop ${n}`, memo: '', num: '', problem: null, match: null,
  suggested_account_id: null, account_id: null, action: 'add', ...extra,
})
const near = { kind: 'near' as const, split_id: 's', transaction_id: 't', date: '2026-03-04', description: 'Paper' }

const draftOf = (rows: ImportRow[], extra: Partial<ImportDraft> = {}): ImportDraft => ({
  id: ID, file_name: 'march.csv', status: 'review', account_id: CHECKING.id, options: {}, version: 'v1', rows, created_by: 'pat@example.com', created_at: '',
  updated_by: 'pat@example.com', updated_at: '', result: null, imported_before: null,
  statement: { name: '', currency: null, ending_balance: null, ending_date: null, warnings: [], format: 'csv', needs: [], csv: null }, ...extra,
})

/** Keeps the draft the way the server does. */
function server(draft: ImportDraft) {
  const state = { draft }
  const next = (change: Partial<ImportDraft>) => (state.draft = { ...state.draft, ...change, version: `v${parseInt(state.draft.version.slice(1), 10) + 1}` })
  return {
    state, next,
    replies: {
      'GET /imports': { items: [], next_cursor: null },
      [`GET /imports/${ID}`]: () => state.draft,
      [`PATCH /imports/${ID}`]: ({ body }: Call) => {
        if (body.version !== state.draft.version) return new Refuse(409, 'stale', 'Changed.')
        const changes = new Map((body.rows as ImportRow[]).map((r) => [r.row, r]))
        return next({ rows: state.draft.rows.map((r) => ({ ...r, ...changes.get(r.row) })) })
      },
      [`POST /imports/${ID}/confirm`]: () => next({ status: 'done', result: { created: ['a', 'b'], matched: [] } }) as unknown,
    },
  }
}

describe('review', () => {
  it('asks for each open row, spreads an account to the same payee, then shows what will be added', async () => {
    const { replies } = server(draftOf([
      row(0, { description: 'Coffee' }), row(1, { description: 'coffee' }), row(2, { action: 'review', match: near, account_id: RENT.id }),
      row(3, { action: 'skip', problem: 'The date cannot be read.', date: null }), row(4, { action: 'skip', match: { ...near, kind: 'imported' } }),
    ]))
    const app = renderApp(`/import/${ID}`, { replies })
    expect(await screen.findByText(/3 rows need a choice/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Check and import' })).not.toBeInTheDocument()

    await app.user.type(screen.getByRole('combobox', { name: 'Account for Coffee' }), 'office{Enter}')
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Account for coffee' })).toHaveValue(SUPPLIES.full_name))
    await app.user.selectOptions(screen.getByRole('combobox', { name: 'What to do with Shop 2' }), 'match')
    await app.user.click(await screen.findByRole('button', { name: 'Check and import' }))

    const dialog = within(await screen.findByRole('dialog', { name: 'Import into Checking?' }))
    expect(dialog.getByText('2 transactions')).toBeInTheDocument()
    expect(dialog.getByText(/1 transaction already in the book/)).toBeInTheDocument()
    expect(dialog.getByText(/2 rows will be skipped/)).toBeInTheDocument()
    expect(dialog.getByRole('row', { name: /Office supplies 2 20.00/ })).toBeInTheDocument()
    expect(app.writes().every((c) => c.method === 'PATCH')).toBe(true)
    await app.user.click(dialog.getByRole('button', { name: 'Add 2 transactions' }))
    expect(await screen.findByRole('heading', { name: '2 transactions added' })).toBeInTheDocument()
  })

  it('does not offer to match a different amount', async () => {
    const { replies } = server(draftOf([row(0, { action: 'review', match: { ...near, kind: 'changed' } })]))
    renderApp(`/import/${ID}`, { replies })
    const options = within(await screen.findByRole('combobox', { name: 'What to do with Shop 0' })).getAllByRole('option').map((o) => o.textContent)
    expect(options).toEqual(['Choose', 'Add anyway', 'Skip'])
  })

  it('keeps choices when someone else changed the import first', async () => {
    const mine = server(draftOf([row(0), row(1)]))
    const app = renderApp(`/import/${ID}`, { replies: mine.replies })
    await screen.findByRole('combobox', { name: 'Account for Shop 0' })
    mine.next({ updated_by: 'sam@example.com', rows: [row(0), row(1, { action: 'skip' })] })
    await app.user.type(screen.getByRole('combobox', { name: 'Account for Shop 0' }), 'rent{Enter}')
    await app.user.click(await screen.findByRole('button', { name: 'Reload' }))
    expect(await screen.findByText(/Changed by sam@example.com/)).toBeInTheDocument()
    await app.user.click(screen.getByRole('button', { name: 'Keep what I typed' }))
    await waitFor(() => expect(mine.state.draft.rows.map((r) => [r.account_id, r.action])).toEqual([[RENT.id, 'add'], [null, 'skip']]))
  })
})

describe('confirm', () => {
  const done = { status: 'done' as const, result: { created: ['a', 'b'], matched: [] } }
  const ready = () => server(draftOf([row(0, { account_id: RENT.id }), row(1, { account_id: RENT.id })]))

  it('sends once, however often it is pressed, and shows that it is working', async () => {
    const { replies, next } = ready()
    let answer: (value: unknown) => void = () => {}
    const path = `POST /imports/${ID}/confirm`
    const app = renderApp(`/import/${ID}`, { replies: { ...replies, [path]: () => new Promise((done) => (answer = done)) } })
    await app.user.click(await screen.findByRole('button', { name: 'Check and import' }))
    const button = await screen.findByRole('button', { name: 'Add 2 transactions' })
    // Two clicks in the same moment, before anything can be redrawn.
    button.click()
    button.click()
    expect(await screen.findByRole('progressbar')).toBeInTheDocument()
    expect(button).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Go back' })).toBeDisabled()
    await app.user.keyboard('{Escape}')
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(app.writes()).toHaveLength(1)
    answer(next(done))
    expect(await screen.findByRole('heading', { name: '2 transactions added' })).toBeInTheDocument()
  })

  it('explains a lost answer and lets it be settled', async () => {
    const { replies, state } = ready()
    const path = `POST /imports/${ID}/confirm`
    const lost = () => ((state.draft = { ...state.draft, status: 'confirming' }), LOST)
    const app = renderApp(`/import/${ID}`, { replies: { ...replies, [path]: lost } })
    await app.user.click(await screen.findByRole('button', { name: 'Check and import' }))
    await app.user.click(await screen.findByRole('button', { name: 'Add 2 transactions' }))
    expect(await screen.findByText(/not known yet whether the rows were added/)).toBeInTheDocument()
    app.replies[path] = replies[path]
    await app.user.click(screen.getByRole('button', { name: 'Finish this import' }))
    expect(await screen.findByRole('heading', { name: '2 transactions added' })).toBeInTheDocument()
  })
})

it('shows the server’s own words after a lost answer, whether or not rows were added', async () => {
  const { replies, state } = server(draftOf([row(0, { account_id: RENT.id })]))
  const path = `POST /imports/${ID}/confirm`
  const app = renderApp(`/import/${ID}`, { replies: { ...replies, [path]: new Refuse(503, 'unavailable', 'The import did not finish, and nothing was added. Try again.') } })
  await app.user.click(await screen.findByRole('button', { name: 'Check and import' }))
  await app.user.click(await screen.findByRole('button', { name: 'Add 1 transaction' }))
  const dialog = await screen.findByRole('dialog')
  expect(await within(dialog).findByText('The import did not finish, and nothing was added. Try again.')).toBeInTheDocument()

  app.replies[path] = () => ((state.draft = { ...state.draft, status: 'confirming' }), new Refuse(503, 'unavailable', 'The rows were added, but the answer was lost.'))
  await app.user.click(within(dialog).getByRole('button', { name: 'Add 1 transaction' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(screen.getByText('The rows were added, but the answer was lost.')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Finish this import' })).toBeInTheDocument()
})

it('settles a statement full of doubtful rows at once, skipping first', async () => {
  const { replies, state } = server(draftOf([0, 1, 2].map((n) => row(n, { action: 'review', match: near })).concat(row(3, { account_id: RENT.id }))))
  const app = renderApp(`/import/${ID}`, { replies })
  const skip = await screen.findByRole('button', { name: 'Skip them all' })
  expect(skip.compareDocumentPosition(screen.getByRole('button', { name: 'Add them all' }))).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
  await app.user.click(skip)
  await waitFor(() => expect(state.draft.rows.map((r) => r.action)).toEqual(['skip', 'skip', 'skip', 'add']))
  expect(app.writes()).toHaveLength(1)
  expect(screen.queryByRole('button', { name: 'Skip them all' })).not.toBeInTheDocument()
})

it('does not offer to finish when the same rows were added meanwhile and need a choice', async () => {
  const { replies, next, state } = server(draftOf([row(0, { account_id: RENT.id }), row(1, { account_id: RENT.id })]))
  const clash = () => {
    next({ rows: state.draft.rows.map((r) => ({ ...r, action: 'review', match: near })) })
    return new Refuse(409, 'stale', 'Some of these transactions were added while you were reviewing.')
  }
  const app = renderApp(`/import/${ID}`, { replies: { ...replies, [`POST /imports/${ID}/confirm`]: clash } })
  await app.user.click(await screen.findByRole('button', { name: 'Check and import' }))
  await app.user.click(await screen.findByRole('button', { name: 'Add 2 transactions' }))
  const dialog = within(await screen.findByRole('dialog'))
  expect(await dialog.findByText('2 rows need a choice before this can be imported.')).toBeInTheDocument()
  expect(dialog.getByText('Some of these transactions were added while you were reviewing.')).toBeInTheDocument()
  expect(dialog.queryByRole('button', { name: /Finish without adding|Add/ })).not.toBeInTheDocument()
  await app.user.click(dialog.getByRole('button', { name: 'Go back' }))
  expect(screen.getByRole('button', { name: 'Skip them all' })).toBeInTheDocument()
})

it('says before confirm that rows are about to be added twice', async () => {
  const { replies } = server(draftOf([0, 1].map((n) => row(n, { action: 'review', match: near, account_id: RENT.id })).concat(row(2, { account_id: RENT.id }))))
  const app = renderApp(`/import/${ID}`, { replies })
  await app.user.click(await screen.findByRole('button', { name: 'Add them all' }))
  await app.user.click(await screen.findByRole('button', { name: 'Check and import' }))
  const dialog = within(await screen.findByRole('dialog'))
  expect(dialog.getByText(/2 transactions to be added look like ones already in the book/)).toBeInTheDocument()
  expect(app.writes().every((c) => c.method === 'PATCH')).toBe(true)
})

it('names the entry a doubtful row looks like, with its other bank id or its other amount', async () => {
  const { replies } = server(draftOf([
    row(0, { action: 'review', match: { ...near, other_id: true, amount: '-10.00' } }),
    row(1, { action: 'review', match: { ...near, kind: 'changed', amount: '-12.50' } }),
  ]))
  renderApp(`/import/${ID}`, { replies })
  expect(await screen.findByText(/Same amount, under another bank id/)).toHaveTextContent(/2026.*Paper$/)
  expect(screen.getByText(/Imported before with another amount/)).toHaveTextContent(/Paper.*12\.50.*in the book/)
})

it('shows warnings above the rows and again before confirm', async () => {
  const start = draftOf([row(0, { account_id: RENT.id })])
  const { replies } = server({ ...start, statement: { ...start.statement, warnings: ['Some rows are listed twice.'] } })
  const app = renderApp(`/import/${ID}`, { replies })
  expect(await screen.findByText('Some rows are listed twice.')).toBeInTheDocument()
  await app.user.click(await screen.findByRole('button', { name: 'Check and import' }))
  expect(within(await screen.findByRole('dialog')).getByText('Some rows are listed twice.')).toBeInTheDocument()
})

it('maps columns against the real file, and will not go on until the date format is chosen', async () => {
  const csv = { mapping: { delimiter: ',' as const, skip: 1, date: 0, description: 1, amount: 2 }, width: 4, header: ['Date', 'Text', 'Amount', 'Ref'], preview: [['Date', 'Text', 'Amount', 'Ref'], ['03/04/2026', 'Shop', '-10.00', 'A1']] }
  const start = draftOf([row(0)], { status: 'options' })
  const { replies, next, state } = server({ ...start, statement: { ...start.statement, csv, needs: ['date_format'] } })
  const put = ({ body }: Call) => {
    if (Object.keys(body.mapping ?? {}).some((key) => key.startsWith('dat') && key !== 'date')) return new Refuse(422, 'invalid', 'This field is not recognised.')
    const mapping = (body.mapping as typeof csv.mapping | undefined) ?? state.draft.statement.csv!.mapping
    const options = { ...state.draft.options, ...(body.date_format ? { date_format: 'dmy' as const } : {}) }
    const needs = options.date_format ? [] : ['date_format' as const]
    return next({ options, status: needs.length ? 'options' : 'review', rows: [row(0, { date: '2026-04-03' })], statement: { ...state.draft.statement, needs, csv: { ...csv, mapping: { ...mapping, ...options } } } })
  }
  const app = renderApp(`/import/${ID}?step=columns`, { replies: { ...replies, [`PUT /imports/${ID}/options`]: put } })
  const go = await screen.findByRole('button', { name: 'Continue to the transactions' })
  expect(go).toBeDisabled()
  expect(screen.getByText(/dates can be read more than one way. Choose the date format/)).toBeInTheDocument()
  await app.user.selectOptions(screen.getByRole('combobox', { name: 'Column 4, Ref' }), 'memo')
  await app.user.selectOptions(screen.getByRole('combobox', { name: 'Date format' }), 'dmy')
  expect(await screen.findByRole('cell', { name: 'April 3, 2026' })).toBeInTheDocument()
  expect(app.writes()[0]!.body).toMatchObject({ version: 'v1', mapping: { date: 0, memo: 3 } })
  // Again, now that the answer carries the date format as well.
  await app.user.selectOptions(screen.getByRole('combobox', { name: 'Column 4, Ref' }), 'num')
  await waitFor(() => expect(app.writes().at(-1)!.body).toMatchObject({ mapping: { num: 3, memo: null } }))
  await waitFor(() => expect(go).toBeEnabled())
  await app.user.click(go)
  expect(await screen.findByRole('table', { name: 'Rows of the statement' })).toBeInTheDocument()
})

it('uploads the file as it is, for the chosen account', async () => {
  const made = draftOf([row(0)])
  const { replies } = server(made)
  const app = renderApp(`/import?account_id=${CHECKING.id}`, { replies: { ...replies, 'POST /imports': { items: [made], next_cursor: null } } })
  const file = new File(['x'], 'march & april.ofx')
  await app.user.upload(await screen.findByLabelText('File'), file)
  await app.user.click(screen.getByRole('button', { name: 'Read the file' }))
  await screen.findByRole('table', { name: 'Rows of the statement' })
  const call = app.writes()[0]!
  expect([call.params.get('filename'), call.params.get('account_id'), call.body.file]).toEqual(['march & april.ofx', CHECKING.id, file])
})

describe('whole book', () => {
  it('will not import over a book in use', async () => {
    renderApp('/book-file', { role: 'admin' })
    expect(await screen.findByText(/only be imported into an empty book/)).toBeInTheDocument()
    expect(screen.queryByLabelText('GnuCash file')).not.toBeInTheDocument()
  })
  it('imports into an empty book after a yes', async () => {
    const app = renderApp('/book-file', { role: 'admin', replies: { 'GET /accounts': { items: [], next_cursor: null }, 'POST /book/import': { accounts: 64, transactions: 2 } } })
    await app.user.upload(await screen.findByLabelText('GnuCash file'), new File(['x'], 'books.gnucash'))
    await app.user.click(screen.getByRole('button', { name: 'Import the book' }))
    expect(app.writes()).toHaveLength(0)
    expect(within(await screen.findByRole('dialog')).getByText(/for everyone.*Everything set up here so far.*is replaced/)).toBeInTheDocument()
    await app.user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Import the book' }))
    expect(await screen.findByText(/64 accounts and 2 transactions/)).toBeInTheDocument()
  })
  it('warns about postponed dates first, and imports without them only when told to', async () => {
    const app = renderApp('/book-file', {
      role: 'admin',
      replies: {
        'GET /accounts': { items: [], next_cursor: null },
        'POST /book/import': ({ params }: { params: URLSearchParams }) =>
          params.get('confirm_lost_dates') ? { accounts: 3, transactions: 0 } : new Refuse(409, 'conflict', 'They will be lost here: Rent on January 5, 2026.', 'confirm_lost_dates'),
      },
    })
    await app.user.upload(await screen.findByLabelText('GnuCash file'), new File(['x'], 'books.gnucash'))
    await app.user.click(screen.getByRole('button', { name: 'Import the book' }))
    await app.user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Import the book' }))
    expect(await screen.findByText(/Rent on January 5, 2026/)).toBeInTheDocument()
    expect(app.writes()).toHaveLength(1)
    await app.user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByText(/Rent on January 5, 2026/)).not.toBeInTheDocument()
    expect(app.writes()).toHaveLength(1)
    await app.user.click(screen.getByRole('button', { name: 'Import the book' }))
    await app.user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Import the book' }))
    await app.user.click(await screen.findByRole('button', { name: 'Import without these dates' }))
    expect(await screen.findByText(/3 accounts/)).toBeInTheDocument()
    expect(app.writes()).toHaveLength(3)
  })
  it('shows a refused export instead of saving it', async () => {
    const app = renderApp('/book-file', { role: 'admin', replies: { 'GET /book/export': new Refuse(500, 'engine', 'The book could not be exported.') } })
    await app.user.click(await screen.findByRole('button', { name: 'Export the book' }))
    expect(await screen.findByText('The book could not be exported.')).toBeInTheDocument()
  })
  it('is for admins only', async () => {
    renderApp('/book-file', { role: 'editor' })
    expect(await screen.findByText('Only admins can see this.')).toBeInTheDocument()
  })
})

it('names every row a closed period stops, in the server\'s own words', async () => {
  const { replies } = server(draftOf([row(0, { account_id: RENT.id }), row(1, { account_id: RENT.id, action: 'skip' }), row(2, { account_id: RENT.id }), row(3, { account_id: RENT.id })]))
  const words = 'The book is closed through 2026-03-03. Skip this row, or open the period again.'
  const app = renderApp(`/import/${ID}`, {
    replies: {
      ...replies,
      'GET /settings': { company: {}, fiscal_year_start: '01-01', default_printed_note: '', closed_through: '2026-03-03', version: 's1' },
      [`POST /imports/${ID}/confirm`]: new Refuse(409, 'conflict', words, 'rows.0'),
    },
  })
  await app.user.click(await screen.findByRole('button', { name: 'Check and import' }))
  await app.user.click(await screen.findByRole('button', { name: 'Add 3 transactions' }))
  const dialog = within(screen.getByRole('dialog'))
  expect(await dialog.findByText(words)).toBeVisible()
  await waitFor(() => expect(within(dialog.getByRole('list', { name: 'Rows this is about' })).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
    expect.stringContaining('Shop 0'), expect.stringContaining('Shop 2'),
  ]))
})
