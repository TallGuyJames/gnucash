import { describe, expect, it } from 'vitest'

import { CHECKING, EUROS, RENT } from '@/test/app'
import {
  actionLabel, changesTo, describe as inWords, emptyForm, formFrom, readForm, review, sizeOf, toSend, type Occurrence, type Schedule, type Scheduled,
} from './scheduled'
import { blankLine } from './splits'

const accounts = new Map([CHECKING, RENT, EUROS].map((a) => [a.id, a]))
const schedule = (change: Partial<Schedule>): Schedule => ({
  frequency: 'monthly', interval: 1, days: null, weekend: 'keep', start_date: '2026-01-05', end_date: null, count: null, ...change,
})

describe('a schedule in words', () => {
  it.each([
    [{ frequency: 'once' }, 'Once, on January 5, 2026'],
    [{ frequency: 'daily', interval: 3 }, 'Every 3 days'],
    [{ frequency: 'weekly' }, 'Every week on Monday'],
    [{ frequency: 'weekly', interval: 2, end_date: '2026-03-01' }, 'Every 2 weeks on Monday, until March 1, 2026'],
    [{ frequency: 'monthly', count: 12 }, 'Every month on the 5th, 12 times'],
    [{ frequency: 'monthly', start_date: '2026-01-31' }, 'Every month on the 31st, or the last day of a shorter month'],
    [{ frequency: 'monthly', weekend: 'before', count: 2 }, 'Every month on the 5th. On a weekend, the Friday before. 2 times in all'],
    [{ frequency: 'twice_monthly', days: [31, 15] }, 'Every month on the 15th and the last day'],
    [{ frequency: 'end_of_month' }, 'Every month on the last day'],
    [{ frequency: 'quarterly', start_date: '2026-01-12' }, 'Every 3 months on the 12th'],
    [{ frequency: 'yearly', start_date: '2028-02-29' }, 'Every year on February 29, or February 28 outside leap years'],
    [{ frequency: 'yearly', weekend: 'after', start_date: '2026-04-15', end_date: '2030-01-01' },
      'Every year on April 15. On a weekend, the Monday after. Ends January 1, 2030'],
  ] as [Partial<Schedule>, string][])('%j', (change, text) => expect(inWords(schedule(change))).toBe(text))
})

const item = (scheduled_id: string, date: string, problem: string | null = null): Occurrence => ({
  scheduled_id, name: scheduled_id, date, number: 1, due: true, auto_create: false, description: '', currency: 'USD', problem,
  splits: [
    { account_id: 'a', account_name: 'A', memo: '', action: '', value: '30.00' },
    { account_id: 'b', account_name: 'B', memo: '', action: '', value: '20.05' },
    { account_id: 'c', account_name: 'C', memo: '', action: '', value: '-50.05' },
  ],
})

describe('review', () => {
  const items = [item('rent', '2026-01-01'), item('loan', '2026-01-15'), item('rent', '2026-02-01'), item('rent', '2026-03-01')]

  it('posts everything unless told otherwise', () => {
    const rows = review(items, new Map())
    expect(actionLabel(rows)).toBe('Post 4')
    expect(toSend(rows)[1]).toEqual({ scheduled_id: 'loan', date: '2026-01-15', action: 'post' })
  })
  it('holds back later dates of a schedule once one is left', () => {
    const rows = review(items, new Map([['rent 2026-01-01', 'skip'], ['rent 2026-02-01', 'later'], ['rent 2026-03-01', 'post']]))
    expect(rows.map((r) => [r.choice, r.waitsFor])).toEqual([['skip', null], ['post', null], ['later', null], ['later', '2026-02-01']])
    expect(actionLabel(rows)).toBe('Post 1 and skip 1')
    expect(toSend(rows)).toHaveLength(2)
  })
  it('never posts one the engine refuses, but can skip it', () => {
    const broken = [item('rent', '2026-01-01', 'An account is gone.'), item('rent', '2026-02-01')]
    expect(toSend(review(broken, new Map([['rent 2026-01-01', 'post']])))).toEqual([])
    expect(toSend(review(broken, new Map([['rent 2026-01-01', 'skip']])))).toHaveLength(2)
  })
  it('shows the size of the entry, or nothing when it is not fixed', () => {
    expect(sizeOf(items[0]!.splits)).toBe('50.05')
    expect(sizeOf([{ ...items[0]!.splits[0]!, value: null }])).toBeNull()
  })
})

describe('the form', () => {
  const filled = () => {
    const form = emptyForm('USD', '2026-01-01')
    form.name = ' Rent '
    form.draft.lines = [blankLine({ account_id: RENT.id, debit: '1,200' }), blankLine({ account_id: CHECKING.id, credit: '1200' }), blankLine()]
    return form
  }
  it('builds the request', () => {
    expect(readForm(filled(), accounts).body).toEqual({
      name: 'Rent', frequency: 'monthly', interval: 1, days: null, weekend: 'keep', start_date: '2026-01-01', end_date: null, count: null,
      auto_create: false, create_days_before: 0, description: '', num: '', notes: '', currency: 'USD',
      splits: [
        { account_id: RENT.id, memo: '', action: '', value: '1200.00' },
        { account_id: CHECKING.id, memo: '', action: '', value: '-1200.00' },
      ],
    })
  })
  it('leaves out settings the kind of schedule does not have', () => {
    const form = { ...filled(), frequency: 'once' as const, interval: '3', weekend: 'after' as const, ends: 'count' as const }
    expect(readForm(form, accounts).body).toMatchObject({ frequency: 'once', interval: 1, weekend: 'keep', count: null })
    expect(readForm({ ...filled(), frequency: 'twice_monthly', firstDay: '1', secondDay: '31' }, accounts).body).toMatchObject({ days: [1, 31] })
  })
  it('names what is wrong', () => {
    const bad = { ...filled(), name: '', interval: '0', ends: 'date' as const, end_date: '2025-01-01', create_days_before: 'soon' }
    const { body, problems } = readForm(bad, accounts)
    expect(body).toBeNull()
    expect(Object.keys(problems).sort()).toEqual(['create_days_before', 'end_date', 'interval', 'name'])
  })
  it('sends only what changed, so a schedule from the desktop keeps its own rule', () => {
    const saved: Scheduled = {
      ...schedule({ frequency: 'custom' }), id: 'x', name: 'Rent', enabled: true, auto_create: false, create_days_before: 0, remind_days_before: 0,
      description: '', num: '', notes: '', currency: 'USD', schedule_text: 'Odd', last_date: null, next_date: null, remaining: null, problem: null, version: 'v',
      splits: [
        { account_id: RENT.id, account_name: 'Rent', memo: '', action: '', value: '5.00' },
        { account_id: CHECKING.id, account_name: 'Checking', memo: '', action: '', value: '-5.00' },
      ],
    }
    const before = readForm(formFrom(saved, 'USD'), accounts).body
    const after = readForm({ ...formFrom(saved, 'USD'), name: 'Office rent' }, accounts).body!
    expect(after).not.toHaveProperty('frequency')
    expect(changesTo(before, after)).toEqual({ name: 'Office rent' })
  })
})
