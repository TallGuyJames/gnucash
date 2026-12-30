import { describe, expect, it } from 'vitest'

import { alike, inColumn, moneyColumns, needsChoice, nextStatementDate, roleOf, setRole, summarize, type ImportRow, type Mapping } from './bank'

const row = (n: number, extra: Partial<ImportRow> = {}): ImportRow => ({
  row: n, date: '2026-03-01', amount: '-10.00', description: 'Coffee', memo: '', num: '', problem: null, match: null,
  suggested_account_id: null, account_id: null, action: 'add', ...extra,
})

describe('the next statement date', () => {
  it.each([
    [null, '2026-06-15', '2026-06-15'],
    ['2026-04-12', '2026-06-15', '2026-05-12'],
    ['2026-04-30', '2026-06-15', '2026-05-31'],
    ['2026-01-31', '2026-06-15', '2026-02-28'],
    ['2026-01-30', '2026-06-15', '2026-02-28'],
    ['2024-01-31', '2026-06-15', '2024-02-29'],
    ['2025-12-31', '2026-06-15', '2026-01-31'],
    ['2026-06-01', '2026-06-15', '2026-06-15'],
  ])('after %s, on %s, is %s', (last, today, next) => expect(nextStatementDate(last, today)).toBe(next))
})

it('puts each amount in one column, by the kind of account', () => {
  expect([inColumn('5.00', 'debit'), inColumn('5.00', 'credit')]).toEqual(['5.00', null])
  expect([inColumn('-5.00', 'debit'), inColumn('-5.00', 'credit')]).toEqual([null, '5.00'])
  expect([inColumn('0.00', 'debit'), inColumn('0.00', 'credit'), inColumn(null, 'debit')]).toEqual(['0.00', null, null])
  expect(moneyColumns('BANK')).toMatchObject({ debit: 'Money in', credit: 'Money out' })
  expect(moneyColumns('CREDIT')).toMatchObject({ debit: 'Payment', credit: 'Charge' })
})

describe('columns of a CSV file', () => {
  const start: Mapping = { delimiter: ',', skip: 1, date: 0, description: 1, amount: 2 }
  it('moves a role to its new column and frees the old one', () => {
    const next = setRole(start, 3, 'date')
    expect([0, 1, 2, 3].map((c) => roleOf(next, c))).toEqual(['', 'description', 'amount', 'date'])
  })
  it('gives a column one role only', () => {
    const next = setRole(start, 0, 'memo')
    expect(roleOf(next, 0)).toBe('memo')
    expect(next.date).toBeNull()
  })
  it('uses one amount column, or separate ones, never both', () => {
    const split = setRole(setRole(start, 3, 'money_in'), 4, 'money_out')
    expect(split).toMatchObject({ amount: null, money_in: 3, money_out: 4 })
    expect(setRole(split, 2, 'amount')).toMatchObject({ amount: 2, money_in: null, money_out: null })
  })
  it('leaves the original alone', () => {
    setRole(start, 0, '')
    expect(start.date).toBe(0)
  })
})

describe('reviewing rows', () => {
  it('knows which rows still need a person', () => {
    expect([row(0), row(1, { account_id: 'x' }), row(2, { action: 'review' }), row(3, { action: 'skip' }), row(4, { action: 'match' })].map(needsChoice)).toEqual([
      true, false, true, false, false,
    ])
  })
  it('offers the same account to the same payee, but never overrides a choice', () => {
    const rows = [row(0), row(1, { description: 'COFFEE' }), row(2, { account_id: 'x' }), row(3, { action: 'skip' }), row(4, { description: 'Tea' })]
    expect(alike(rows, rows[0]!).map((r) => r.row)).toEqual([1])
  })
  it('adds up exactly what will be added', () => {
    const s = summarize([
      row(0, { amount: '0.10', account_id: 'a' }), row(1, { amount: '0.20', account_id: 'a' }), row(2, { amount: '-0.30', account_id: 'b' }),
      row(3, { amount: '99.00', action: 'match' }), row(4, { amount: null, action: 'skip', problem: 'The amount cannot be read.' }),
    ])
    expect(s).toEqual({
      add: 3, match: 1, skip: 1, debit: '0.30', credit: '0.30',
      accounts: [{ id: 'a', count: 2, amount: '0.30' }, { id: 'b', count: 1, amount: '-0.30' }],
    })
  })
})
