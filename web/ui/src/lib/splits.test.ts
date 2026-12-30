import { describe, expect, it } from 'vitest'

import { ACCOUNTS, CHECKING, EUROS, EXPENSES, PAPER, RENT, SALES, SUPPLIES } from '@/test/app'
import { absorb, blankLine, draftFrom, finish, imbalance, type Draft } from './splits'

const byId = new Map(ACCOUNTS.map((a) => [a.id, a]))
const draft = (lines: Draft['lines'], extra: Partial<Draft> = {}): Draft => ({
  date: '2026-03-02', num: '', description: 'Test', notes: '', currency: 'USD', lines, ...extra,
})

describe('imbalance', () => {
  it('adds many lines exactly', () => {
    const lines = Array.from({ length: 300 }, () => blankLine({ debit: '0.10' }))
    expect(imbalance([...lines, blankLine({ credit: '30.00' })])).toBe('0.00')
    expect(imbalance([...lines, blankLine({ credit: '29.99' })])).toBe('0.01')
  })
  it('ignores what cannot be read yet', () => {
    expect(imbalance([blankLine({ debit: '5' }), blankLine({ credit: '-' })])).toBe('5')
  })
  it('treats a negative debit as a credit', () => {
    expect(imbalance([blankLine({ debit: '-5.00' }), blankLine({ debit: '5.00' })])).toBe('0.00')
  })
})

describe('absorb', () => {
  it('puts the whole difference on one line, whatever it held before', () => {
    const [a, b, c] = [blankLine({ debit: '70.25' }), blankLine({ debit: '29.75' }), blankLine({ credit: '3' })]
    expect(absorb([a, b, c], c.key, 'USD')[2]).toMatchObject({ debit: '', credit: '100.00' })
  })
  it('leaves nothing on the line when the rest already balances', () => {
    const [a, b, c] = [blankLine({ debit: '1' }), blankLine({ credit: '1' }), blankLine()]
    expect(absorb([a, b, c], c.key, 'USD')[2]).toMatchObject({ debit: '', credit: '' })
  })
})

describe('finish', () => {
  it('sends back a fetched transaction unchanged', () => {
    const { body } = finish(draftFrom(PAPER), byId)
    expect(body!.splits.map((s) => [s.id, s.value, s.amount])).toEqual(PAPER.splits.map((s) => [s.id, s.value, s.amount]))
  })

  it('builds signed decimal strings and drops empty lines', () => {
    const { body, problems } = finish(
      draft([
        blankLine({ account_id: SUPPLIES.id, debit: '1,000.5' }), blankLine({ account_id: RENT.id, debit: '99.50' }),
        blankLine({ account_id: CHECKING.id, credit: '$1,100' }), blankLine(),
      ]),
      byId,
    )
    expect(problems).toEqual({ lines: {} })
    expect(body!.splits.map((s) => s.value)).toEqual(['1000.50', '99.50', '-1100.00'])
  })

  it('refuses one cent of difference', () => {
    const { body, problems } = finish(draft([blankLine({ account_id: SUPPLIES.id, debit: '10.00' }), blankLine({ account_id: CHECKING.id, credit: '9.99' })]), byId)
    expect(body).toBeNull()
    expect(problems.form).toMatch(/must be equal/)
  })

  it('refuses fractions of a cent instead of rounding them', () => {
    const lines = [blankLine({ account_id: SUPPLIES.id, debit: '10.005' }), blankLine({ account_id: CHECKING.id, credit: '10.005' })]
    const { body, problems } = finish(draft(lines), byId)
    expect(body).toBeNull()
    expect(problems.lines[lines[0]!.key]?.value).toMatch(/2 decimal places/)
  })

  it('refuses a missing account, a grouping account, one line and a bad date', () => {
    const none = blankLine({ debit: '5' })
    const group = blankLine({ account_id: EXPENSES.id, credit: '5' })
    const result = finish(draft([none, group], { date: '2026-02-30' }), byId)
    expect(result.body).toBeNull()
    expect(result.problems.date).toBeTruthy()
    expect(result.problems.lines[none.key]?.account).toBe('Choose an account.')
    expect(result.problems.lines[group.key]?.account).toMatch(/only groups/)
    expect(finish(draft([blankLine({ account_id: SALES.id, debit: '0' })]), byId).problems.form).toMatch(/two lines/)
  })

  it('needs the second amount for another currency and gives it the right sign', () => {
    const lines = [blankLine({ account_id: EUROS.id, credit: '110.00' }), blankLine({ account_id: SUPPLIES.id, debit: '110.00' })]
    expect(finish(draft(lines), byId).problems.lines[lines[0]!.key]?.amount).toBe('Enter the amount in EUR.')
    lines[0]!.amount = '100'
    expect(finish(draft(lines), byId).body!.splits[0]).toMatchObject({ value: '-110.00', amount: '-100' })
  })
})

describe('finish', () => {
  it('refuses a year typed with two digits', () => {
    const draft: Draft = { date: '0026-01-05', num: '', description: '', notes: '', currency: 'USD', lines: [] }
    expect(finish(draft, new Map()).problems.date).toBe('Enter all four digits of the year.')
    expect(finish({ ...draft, date: '2026-01-05' }, new Map()).problems.date).toBeUndefined()
  })
})
