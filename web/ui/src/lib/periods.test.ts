import { expect, it } from 'vitest'

import { fiscalYearStart, periods } from './periods'

const spans = (today: string, start?: string) => Object.fromEntries(periods(today, start).map((p) => [p.id, `${p.start} ${p.end}`]))

it('knows months, quarters and leap days', () => {
  expect(spans('2028-03-31')).toEqual({
    month: '2028-03-01 2028-03-31', 'last-month': '2028-02-01 2028-02-29', quarter: '2028-01-01 2028-03-31',
    'last-quarter': '2027-10-01 2027-12-31', 'to-date': '2028-01-01 2028-03-31',
    year: '2028-01-01 2028-12-31', 'last-year': '2027-01-01 2027-12-31',
  })
  expect(spans('2026-01-15')['last-month']).toBe('2025-12-01 2025-12-31')
  expect(spans('2026-12-30').month).toBe('2026-12-01 2026-12-31')
})

it('follows a fiscal year that starts elsewhere', () => {
  expect(spans('2026-06-30', '07-01').year).toBe('2025-07-01 2026-06-30')
  expect(spans('2026-07-01', '07-01').year).toBe('2026-07-01 2027-06-30')
  expect(spans('2026-07-01', '07-01')['last-year']).toBe('2025-07-01 2026-06-30')
  expect(fiscalYearStart('2026-04-05', '04-06')).toBe('2025-04-06')
})
