import { describe, expect, it } from 'vitest'

import {
  absolute, add, compare, currencyPlaces, equal, format, isZero, negate, parseInput, round, sign, subtract, withPlaces,
} from './money'

describe('arithmetic', () => {
  it('is exact where floats are not', () => {
    expect(add('0.1', '0.2')).toBe('0.3')
    expect(add('1.10', '2.20')).toBe('3.30')
    expect(subtract('4.35', '4.34')).toBe('0.01')
  })

  it('rounds half away from zero', () => {
    expect(round('29.995', 2)).toBe('30.00')
    expect(round('29.9949', 2)).toBe('29.99')
    expect(round('-0.005', 2)).toBe('-0.01')
    expect(round('10.5', 2)).toBe('10.5')
    expect(round('100.5', 0)).toBe('101')
  })

  it('stays exact past the float integer limit', () => {
    expect(add('9007199254740993.01', '0.01')).toBe('9007199254740993.02')
    expect(add('99999999999999999999999.99', '0.01')).toBe('100000000000000000000000.00')
  })

  it('sums ten thousand pennies without drift', () => {
    expect(add(...Array.from({ length: 10_000 }, () => '0.01'))).toBe('100.00')
  })

  it('keeps the widest scale', () => {
    expect(add('1', '0.125')).toBe('1.125')
    expect(add('5', '5')).toBe('10')
    expect(add()).toBe('0')
  })

  it('handles values between zero and one, both signs', () => {
    expect(negate('0.05')).toBe('-0.05')
    expect(negate('-0.05')).toBe('0.05')
    expect(add('-0.05', '0.02')).toBe('-0.03')
    expect(add('-1.00', '1.00')).toBe('0.00')
  })

  it('never produces negative zero', () => {
    expect(negate('0.00')).toBe('0.00')
    expect(sign('-0.00')).toBe(0)
    expect(format('-0.00')).toBe('0.00')
  })

  it('compares by value and not by text', () => {
    expect(equal('1.5', '1.500')).toBe(true)
    expect(compare('10', '9')).toBe(1)
    expect(compare('-10', '-9')).toBe(-1)
    expect(isZero('0.000')).toBe(true)
    expect(absolute('-3.20')).toBe('3.20')
    expect(absolute('3.20')).toBe('3.20')
  })

  it.each(['', ' ', '1,000', '1e5', 'NaN', 'Infinity', '.5', '5.', '+5', '--5', '0x10', '1.2.3'])(
    'refuses %j as an amount',
    (bad) => expect(() => add(bad, '1')).toThrow(/Not a decimal/),
  )

  it('balances random splits exactly', () => {
    let seed = 42
    const next = () => (seed = (seed * 1103515245 + 12345) % 2147483648)
    for (let round = 0; round < 200; round++) {
      const values = Array.from({ length: 12 }, () => `${next() % 2 ? '-' : ''}${next() % 1_000_000}.${String(next() % 100).padStart(2, '0')}`)
      expect(isZero(add(...values, negate(add(...values))))).toBe(true)
      expect(add(...values)).toBe(add(...[...values].reverse()))
    }
  })
})

describe('withPlaces', () => {
  it('pads and trims without rounding', () => {
    expect(withPlaces('5', 2)).toBe('5.00')
    expect(withPlaces('5.100', 2)).toBe('5.10')
    expect(withPlaces('-0.5', 2)).toBe('-0.50')
    expect(withPlaces('100.00', 0)).toBe('100')
  })
  it('refuses to drop a digit that matters', () => {
    expect(withPlaces('5.005', 2)).toBeNull()
    expect(withPlaces('0.5', 0)).toBeNull()
  })
})

describe('parseInput', () => {
  it.each([
    ['60', '60'], ['60.00', '60.00'], [' 1,234.50 ', '1234.50'], ['1,234,567', '1234567'], ['$60', '60'],
    ['-$60.10', '-60.10'], ['(12.00)', '-12.00'], ['($1,200.00)', '-1200.00'], ['-5', '-5'], ['\u22125', '-5'],
    ['.5', '0.5'], ['7.', '7'], ['007', '7'], ['-0', '0'], ['0.10', '0.10'],
  ])('reads %j as %s', (typed, expected) => expect(parseInput(typed)).toBe(expected))

  it.each(['', '   ', '-', '.', '$', '()', 'abc', '1,23', '1,2345', ',123', '12,34.5', '1.2.3', '1e3', '5-', '--5', '(-5)', '1 000', '12a'])(
    'refuses %j',
    (typed) => expect(parseInput(typed)).toBeNull(),
  )
})

describe('format', () => {
  it('groups thousands and pads decimals', () => {
    expect(format('0')).toBe('0.00')
    expect(format('999.9')).toBe('999.90')
    expect(format('1000')).toBe('1,000.00')
    expect(format('1234567.89')).toBe('1,234,567.89')
    expect(format('123456789012345678901.20')).toBe('123,456,789,012,345,678,901.20')
  })
  it('uses a real minus sign', () => expect(format('-1234.5')).toBe('\u22121,234.50'))
  it('follows the currency', () => {
    expect(format('1500', 'JPY')).toBe('1,500')
    expect(format('1.5', 'KWD')).toBe('1.500')
    expect(currencyPlaces('USD')).toBe(2)
    expect(currencyPlaces('not a currency')).toBe(2)
  })
  it('shows an engine fraction as it is, and refuses to add it', () => {
    expect(format('-1/3')).toBe('\u22121/3')
    expect(negate('1/3')).toBe('-1/3')
    expect(sign('-1/3')).toBe(-1)
    expect(() => add('1/3', '1')).toThrow(/Not a decimal/)
  })
  it('never hides decimals the engine sent', () => expect(format('12.3456', 'USD')).toBe('12.3456'))
  it('round-trips through what a person could paste back', () => {
    for (const v of ['0.01', '-0.01', '1234567.89', '-1000.00']) expect(parseInput(format(v))).toBe(v)
  })
})

describe('parseInput with a currency', () => {
  it('refuses the sign of another currency instead of dropping it', () => {
    expect(parseInput('€12', 'USD')).toBeNull()
    expect(parseInput('$12', 'EUR')).toBeNull()
    expect(parseInput('€12', 'EUR')).toBe('12')
    expect(parseInput('-$12.50', 'CAD')).toBe('-12.50')
    expect(parseInput('12', 'NASDAQ::ACME')).toBe('12')
  })
})
