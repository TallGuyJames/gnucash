import { isSecurityType } from './accounts'
import { currencyPlaces, format, parseInput, sign, withPlaces, type Decimal } from './money'
import type { Account, Transaction } from './types'

export type Price = { id: string; commodity: string; currency: string; date: string; price: Decimal; source: string; version: string }
export type Security = {
  /** "NASDAQ::ACME" */
  id: string
  symbol: string
  exchange: string
  name: string
  code: string
  places: number
  latest_price: Price | null
  version: string
}
export type Currency = { code: string; name: string; fraction: number }

export type Holding = {
  account_id: string
  account_name: string
  security: string
  symbol: string
  name: string
  quantity: Decimal
  currency: string | null
  cost: Decimal | null
  price: Price | null
  value: Decimal | null
  unrealised_gain: Decimal | null
  price_outdated: boolean
  needs_gains: boolean
}
export type HoldingTotal = { currency: string; cost: Decimal | null; value: Decimal | null; unrealised_gain: Decimal | null }

export type Sale = {
  transaction_id: string
  date: string
  account_id: string
  account_name: string
  security: string
  currency: string
  shares: Decimal
  proceeds: Decimal
  cost: Decimal | null
  gain: Decimal | null
}
export type Trade = Transaction & { realised_gain: Decimal | null }

const isMoney = (a: Account) => !a.placeholder && !a.hidden && !a.currency.includes('::')

/** Where money for shares can come from or go to. */
export const canPayFrom = (a: Account): boolean => isMoney(a) && ['BANK', 'CASH', 'ASSET', 'CREDIT', 'LIABILITY', 'EQUITY'].includes(a.type)
export const isIncome = (a: Account): boolean => isMoney(a) && a.type === 'INCOME'
export const isExpense = (a: Account): boolean => isMoney(a) && a.type === 'EXPENSE'
export const canTakeGain = (a: Account): boolean => isIncome(a) || isExpense(a)
export const canHoldShares = (a: Account): boolean => a.type === 'ASSET' || isSecurityType(a.type)

/** Drop zeros that say nothing: "15.0000" is 15 shares, "0.2500" is 0.25. */
export const tidyShares = (quantity: Decimal): Decimal => (quantity.includes('.') ? quantity.replace(/\.?0+$/, '') : quantity)

/** At least two decimal places, and more only where they say something: "30.00", "17.255". */
export const showPrice = (price: Decimal): string => format(tidyShares(price))

// Trades

export type TradeKind = 'buy' | 'sell' | 'dividend' | 'split'

/** Amounts are raw text until sent. */
export type TradeForm = {
  account_id: string | null
  date: string
  shares: string
  priceBy: 'price' | 'amount'
  price: string
  /** Total before fees, or the dividend. */
  amount: string
  cash_account_id: string | null
  fee: string
  fee_account_id: string | null
  gain_account_id: string | null
  income_account_id: string | null
  new_shares: string
  old_shares: string
  description: string
}

const above = (text: string): Decimal | null => {
  const read = parseInput(text)
  return read !== null && sign(read) > 0 ? read : null
}

/** Check a trade, and build the request only if all of it is right. */
export function readTrade(kind: TradeKind, form: TradeForm, currency: string) {
  const problems: Partial<Record<keyof TradeForm, string>> = {}
  const body: Record<string, unknown> = { account_id: form.account_id, date: form.date, description: form.description.trim() }
  const places = currencyPlaces(currency)
  const money = (field: 'amount' | 'fee', missing: string) => {
    const read = above(form[field])
    const exact = read === null ? null : withPlaces(read, places)
    if (read === null) problems[field] = missing
    else if (exact === null) problems[field] = `${currency} amounts have ${places} decimal places.`
    else body[field] = exact
  }
  const pick = (field: 'cash_account_id' | 'gain_account_id' | 'income_account_id') => {
    if (form[field]) body[field] = form[field]
    else problems[field] = 'Choose an account.'
  }

  if (!form.account_id) problems.account_id = 'Choose an account.'
  if (!form.date) problems.date = 'Enter a date.'

  if (kind === 'split') {
    for (const field of ['new_shares', 'old_shares'] as const) {
      const n = /^\d{1,5}$/.test(form[field].trim()) ? parseInt(form[field], 10) : 0
      if (n < 1 || n > 10000) problems[field] = 'Enter a whole number from 1 to 10,000.'
      else body[field] = n
    }
    if (body.new_shares !== undefined && body.new_shares === body.old_shares) problems.new_shares = 'The two numbers must differ.'
  } else {
    pick('cash_account_id')
    if (kind === 'dividend') {
      money('amount', 'Enter an amount above zero.')
      pick('income_account_id')
    } else {
      const shares = above(form.shares)
      if (shares === null) problems.shares = 'Enter how many shares.'
      else body.shares = shares
      if (form.priceBy === 'amount') money('amount', 'Enter an amount above zero.')
      else {
        const price = above(form.price)
        if (price === null) problems.price = 'Enter a price above zero.'
        else body.price = price
      }
      if (form.fee.trim() && !/^[0.,\s]+$/.test(form.fee)) {
        money('fee', 'Enter an amount such as 4.95.')
        if (form.fee_account_id) body.fee_account_id = form.fee_account_id
      }
      if (kind === 'sell') pick('gain_account_id')
    }
  }
  return { body: Object.keys(problems).length ? null : body, problems }
}
