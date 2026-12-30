import { describe, expect, it } from 'vitest'

import { ACCOUNTS, CHECKING, EXPENSES, RENT, SALES, SUPPLIES } from '@/test/app'
import { cellKey, currentPeriod, gridRows, periodName, readEdits, savedAmounts, shown, shownTotal, type Budget } from './budgets'

const budget: Budget = {
  id: 'b', name: 'Plan', description: '', frequency: 'monthly', start_date: '2026-01-01', end_date: '2026-02-28', periods: 2, version: 'v1',
  period_dates: [{ start: '2026-01-01', end: '2026-01-31' }, { start: '2026-02-01', end: '2026-02-28' }],
  amounts: [{ account_id: SALES.id, account_name: 'Income:Sales', amounts: ['-500.00', null] }],
}
const byId = new Map(ACCOUNTS.map((a) => [a.id, a]))

it('names periods', () => {
  expect(periodName(budget.period_dates[0]!)).toBe('Jan 26')
  expect(periodName({ start: '2026-01-01', end: '2026-03-31' })).toBe('Jan 26 – Mar 26')
  expect(periodName({ start: '2026-01-01', end: '2026-12-31' })).toBe('2026')
  expect(currentPeriod(budget.period_dates, '2026-02-28')).toBe(1)
  expect(currentPeriod(budget.period_dates, '2026-03-01')).toBeNull()
})

it('offers income and expenses, and other accounts only when used', () => {
  const names = (b: Budget) => gridRows(ACCOUNTS, b).map((r) => r.account.name)
  expect(names(budget)).toEqual(['Sales', 'Expenses', 'Office supplies', 'Rent'])
  expect(names({ ...budget, amounts: [{ account_id: CHECKING.id, account_name: '', amounts: ['1.00', null] }] })).toContain('Checking')
})

describe('typed amounts', () => {
  const read = (typed: [string, number, string][]) => readEdits(new Map(typed.map(([id, at, text]) => [cellKey(id, at), text])), savedAmounts(budget), byId)
  it('stores income as negative and expenses as positive', () => {
    expect(read([[SALES.id, 1, '1,250'], [RENT.id, 0, '900']]).changes).toEqual([
      { account_id: SALES.id, period: 1, amount: '-1250.00' }, { account_id: RENT.id, period: 0, amount: '900.00' },
    ])
  })
  it('clears with an empty box, and leaves out what did not change', () => {
    expect(read([[SALES.id, 0, ' '], [SALES.id, 1, '']]).changes).toEqual([{ account_id: SALES.id, period: 0, amount: null }])
    expect(read([[SALES.id, 0, '500']]).changes).toEqual([])
    expect(read([[SUPPLIES.id, 0, '0']]).changes).toEqual([{ account_id: SUPPLIES.id, period: 0, amount: '0.00' }])
  })
  it('marks what it cannot read', () => {
    const { changes, wrong } = read([[RENT.id, 0, 'lots'], [EXPENSES.id, 0, '1.005']])
    expect(changes).toEqual([])
    expect(wrong.size).toBe(2)
  })
})

it('makes a shortfall negative, both for income and for expenses', () => {
  // Engine: planned -500, got -400. The engine's difference is -100.
  expect(shown({ budget: '-500.00', actual: '-400.00', difference: '-100.00' }, 'INCOME')).toEqual({ budget: '500.00', actual: '400.00', difference: '-100.00' })
  expect(shown({ budget: '100.00', actual: '130.00', difference: '-30.00' }, 'EXPENSE')).toEqual({ budget: '100.00', actual: '130.00', difference: '-30.00' })
  expect(shown({ budget: '100.00', actual: '130.00', difference: '-30.00' }, 'BANK').difference).toBe('30.00')
  expect(shownTotal({ budget: '-400.00', actual: '-270.00', difference: '-130.00' })).toEqual({ budget: '400.00', actual: '270.00', difference: '-130.00' })
})
