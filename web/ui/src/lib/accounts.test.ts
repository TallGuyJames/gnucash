import { describe, expect, it } from 'vitest'

import { account, ACCOUNTS, CHECKING, EXPENSES, RENT, SUPPLIES } from '@/test/app'
import { canSitUnder, forDisplay, searchAccounts, treeRows, withDescendants } from './accounts'

describe('forDisplay', () => {
  it('flips credit accounts only', () => {
    for (const type of ['INCOME', 'LIABILITY', 'CREDIT', 'PAYABLE', 'EQUITY'] as const) expect(forDisplay('-50.00', type)).toBe('50.00')
    for (const type of ['BANK', 'CASH', 'ASSET', 'EXPENSE', 'RECEIVABLE', 'STOCK', 'MUTUAL', 'TRADING'] as const) expect(forDisplay('-50.00', type)).toBe('-50.00')
  })
})

describe('searchAccounts', () => {
  const names = (typed: string) => searchAccounts(ACCOUNTS, typed).map((a) => a.full_name)
  it('finds by part of a name, by path and by code', () => {
    expect(names('off sup')).toEqual([SUPPLIES.full_name])
    expect(names('exp:rent')).toEqual([RENT.full_name])
    expect(names('6100')).toEqual([SUPPLIES.full_name])
    expect(names('zzz')).toEqual([])
  })
  it('puts a name that starts with the text first', () => {
    const group = account(20, 'Rental car', 'EXPENSE', { full_name: 'Expenses:Travel:Rental car' })
    const inside = account(21, 'Fuel', 'EXPENSE', { full_name: 'Expenses:A rental:Fuel' })
    expect(searchAccounts([inside, group], 'rental')[0]).toBe(group)
  })
})

describe('treeRows', () => {
  it('nests, folds and hides', () => {
    expect(treeRows(ACCOUNTS).find((r) => r.account === RENT)?.depth).toBe(1)
    expect(treeRows(ACCOUNTS, { collapsed: new Set([EXPENSES.id]) }).map((r) => r.account)).not.toContain(RENT)
    const hidden = ACCOUNTS.map((a) => (a.id === CHECKING.id ? { ...a, hidden: true } : a))
    expect(treeRows(hidden).map((r) => r.account.id)).not.toContain(CHECKING.id)
    expect(treeRows(hidden, { showHidden: true }).map((r) => r.account.id)).toContain(CHECKING.id)
  })
  it('still shows a visible account inside a hidden one', () => {
    const list = ACCOUNTS.map((a) => (a.id === EXPENSES.id ? { ...a, hidden: true } : a))
    expect(treeRows(list).map((r) => r.account.id)).toContain(RENT.id)
  })
})

it('keeps an account out of itself and out of the wrong family', () => {
  expect(withDescendants(EXPENSES.id, ACCOUNTS)).toEqual(new Set([EXPENSES.id, SUPPLIES.id, RENT.id]))
  expect(canSitUnder('EXPENSE', 'INCOME')).toBe(true)
  expect(canSitUnder('EXPENSE', 'BANK')).toBe(false)
  expect(canSitUnder('BANK', 'ROOT')).toBe(true)
})
