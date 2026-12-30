import { describe, expect, it } from 'vitest'

import { readTrade, showPrice, tidyShares, type TradeForm } from './investments'

const form = (change: Partial<TradeForm>): TradeForm => ({
  account_id: 'stock', date: '2026-01-05', shares: '10', priceBy: 'price', price: '12.3456', amount: '', cash_account_id: 'bank', fee: '', fee_account_id: null,
  gain_account_id: null, income_account_id: null, new_shares: '2', old_shares: '1', description: '', ...change,
})
const base = { account_id: 'stock', date: '2026-01-05', description: '' }

it('drops zeros that say nothing', () => {
  expect(['15.0000', '0.2500', '100', '-3.10', '0.0000'].map(tidyShares)).toEqual(['15', '0.25', '100', '-3.1', '0'])
})

it('shows prices with at least two places', () => {
  expect(['30', '32.5', '17.2550', '1234.5'].map(showPrice)).toEqual(['30.00', '32.50', '17.255', '1,234.50'])
})

describe('trades', () => {
  it('sends a price or a total, never both', () => {
    expect(readTrade('buy', form({ amount: '99' }), 'USD').body).toEqual({ ...base, cash_account_id: 'bank', shares: '10', price: '12.3456' })
    expect(readTrade('buy', form({ priceBy: 'amount', amount: '1,000' }), 'USD').body).toEqual({ ...base, cash_account_id: 'bank', shares: '10', amount: '1000.00' })
  })
  it('sends a fee account only with a fee', () => {
    expect(readTrade('buy', form({ fee_account_id: 'fees', fee: '0.00' }), 'USD').body).not.toHaveProperty('fee_account_id')
    expect(readTrade('buy', form({ fee_account_id: 'fees', fee: '4.95' }), 'USD').body).toMatchObject({ fee: '4.95', fee_account_id: 'fees' })
  })
  it('needs a place for the gain when selling', () => {
    expect(readTrade('sell', form({}), 'USD').problems).toEqual({ gain_account_id: 'Choose an account.' })
  })
  it('refuses amounts that are not above zero or too fine for the currency', () => {
    expect(Object.keys(readTrade('buy', form({ shares: '-1', price: '0', fee: 'x' }), 'USD').problems)).toEqual(['shares', 'price', 'fee'])
    expect(readTrade('dividend', form({ income_account_id: 'income', amount: '1.005' }), 'USD').problems.amount).toMatch(/2 decimal places/)
  })
  it('sends a stock split as whole numbers', () => {
    expect(readTrade('split', form({ new_shares: '3', old_shares: '2' }), 'USD').body).toEqual({ ...base, new_shares: 3, old_shares: 2 })
    expect(readTrade('split', form({ new_shares: '1.5' }), 'USD').body).toBeNull()
    expect(readTrade('split', form({ new_shares: '1' }), 'USD').problems.new_shares).toMatch(/must differ/)
  })
})
