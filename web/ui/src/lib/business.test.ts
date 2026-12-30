import { expect, it } from 'vitest'

import { gross, isBlankLine, lineFrom, lineTotal, newLine, parseDiscount, readLines, SIDES, spread, typedDiscount } from './business'
import type { DocumentLine } from './business-types'

const SAVED: DocumentLine = {
  id: 'l1', date: '2026-03-02', description: 'Flyers', action: 'Hours', notes: 'n', account_id: 'a1', account_name: 'Sales', quantity: '2.00',
  price: '10.50', taxable: true, tax_table_id: 't1', tax_table_name: 'State', tax_included: true, subtotal: '18.90', tax: '1.00',
  discount: '10.00', discount_type: 'percent', discount_how: 'after_tax',
}

it('reads a discount as a percentage or an amount', () => {
  const percent = (discount: string) => parseDiscount({ discount, discount_type: 'percent' })
  const amount = (discount: string) => parseDiscount({ discount, discount_type: 'amount' }, 'USD')
  expect(percent('')).toEqual({ discount: '0', discount_type: 'percent' })
  expect(amount(' ')).toEqual({ discount: '0', discount_type: 'percent' })
  expect(percent(' 10 ')).toEqual({ discount: '10', discount_type: 'percent' })
  expect(amount('10')).toEqual({ discount: '10', discount_type: 'amount' })
  expect(amount('1,000.50')).toEqual({ discount: '1000.50', discount_type: 'amount' })
  for (const bad of ['ten', '-5', '101', '$5']) expect(percent(bad)).toBeNull()
  for (const bad of ['ten', '-5']) expect(amount(bad)).toBeNull()
})

it('lets a typed sign choose the kind of discount', () => {
  expect(typedDiscount('10%')).toEqual({ discount: '10', discount_type: 'percent' })
  expect(typedDiscount('$5')).toEqual({ discount: '$5', discount_type: 'amount' })
  expect(typedDiscount('5')).toEqual({ discount: '5' })
})

it('shows a line after its discount, unless that needs the tax rules', () => {
  const line = newLine({ quantity: '3', price: '33.33', discount: '10' })
  expect(lineTotal(line, false, 'USD')).toEqual({ value: '89.99', discounted: true })
  expect(lineTotal({ ...line, discount_type: 'amount' }, false, 'USD')).toEqual({ value: '89.99', discounted: true })
  expect(lineTotal({ ...line, discount: '' }, true, 'USD')).toEqual({ value: '99.99', discounted: true })
  expect(lineTotal(line, true, 'USD')).toEqual({ value: '99.99', discounted: false })
  expect(lineTotal({ ...line, saved: SAVED }, false, 'USD')).toEqual({ value: '99.99', discounted: false })
  expect(lineTotal({ ...line, price: '' }, false, 'USD')).toBeNull()
})

it('multiplies exactly', () => {
  expect(gross(newLine({ quantity: '3', price: '0.10' }))).toBe('0.30')
  expect(gross(newLine({ quantity: '1.005', price: '99999999999.99' }))).toBe('100499999999.98995')
  expect(gross(newLine({ quantity: '-2', price: '5' }))).toBe('-10')
  expect(gross(newLine({ price: '' }))).toBeNull()
  // A price in another currency is a mistake, not a number.
  expect(gross(newLine({ price: '£5' }), 'USD')).toBeNull()
  expect(gross(newLine({ price: '$5' }), 'USD')).toBe('5')
})

it('sends back what the screen does not show', () => {
  const { sent } = readLines(SIDES.customer, [lineFrom(SAVED)], undefined)
  expect(sent[0]!.body).toEqual({
    id: 'l1', date: '2026-03-02', action: 'Hours', notes: 'n', description: 'Flyers', account_id: 'a1', quantity: '2', price: '10.50',
    discount: '10', discount_type: 'percent', discount_how: 'after_tax', taxable: true, tax_table_id: 't1', tax_included: true,
  })
})

it('leaves the tax to the server on a new line, and never sends a discount on a bill', () => {
  const { sent } = readLines(SIDES.vendor, [newLine({ description: 'Paper', account_id: 'a1', price: '5' }), newLine({ account_id: 'a1' })], undefined)
  expect(sent.map((s) => s.body)).toEqual([{ description: 'Paper', account_id: 'a1', quantity: '1', price: '5' }])
})

it('names every field that is wrong', () => {
  const line = newLine({ description: 'x', quantity: 'two', discount: 'some' })
  expect(Object.keys(readLines(SIDES.customer, [line], undefined).problems[line.key]!).sort()).toEqual(['account_id', 'discount', 'price', 'quantity'])
  expect(isBlankLine(newLine({ account_id: 'a1' }))).toBe(true)
})

it('shares a payment out oldest first and stops when it runs out', () => {
  const documents = [{ id: 'a', balance: '100.00' }, { id: 'b', balance: '50.00' }, { id: 'c', balance: '5.00' }]
  expect(spread('120.10', documents)).toEqual({ a: '100.00', b: '20.10' })
  expect(spread('500', documents)).toEqual({ a: '100.00', b: '50.00', c: '5.00' })
  expect(spread('0', documents)).toEqual({})
})
