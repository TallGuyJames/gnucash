import { addDays } from './dates'

export type Period = { id: string; label: string; start: string; end: string }

const pad = (n: number) => `${n}`.padStart(2, '0')

/** First day of the month that is `months` away from the month of `iso`. */
function monthStart(iso: string, months = 0): string {
  const [year = 0, month = 1] = iso.split('-').map((part) => parseInt(part, 10))
  const index = year * 12 + (month - 1) + months
  return `${Math.floor(index / 12)}-${pad((index % 12) + 1)}-01`
}

const nextYear = (iso: string, by: number) => `${parseInt(iso.slice(0, 4), 10) + by}${iso.slice(4)}`

/** First day of the fiscal year that holds `today`. `start` is "MM-DD". */
export function fiscalYearStart(today: string, start = '01-01'): string {
  const here = `${today.slice(0, 4)}-${start}`
  return here <= today ? here : nextYear(here, -1)
}

/** The spans people report on. Quarters follow the calendar. Dates include both ends. */
export function periods(today: string, fiscalStart = '01-01'): Period[] {
  const month = monthStart(today)
  const quarter = monthStart(today, -((parseInt(today.slice(5, 7), 10) - 1) % 3))
  const year = fiscalYearStart(today, fiscalStart)
  const span = (id: string, label: string, start: string, next: string) => ({ id, label, start, end: addDays(next, -1) })
  return [
    span('month', 'This month', month, monthStart(month, 1)),
    span('last-month', 'Last month', monthStart(month, -1), month),
    span('quarter', 'This quarter', quarter, monthStart(quarter, 3)),
    span('last-quarter', 'Last quarter', monthStart(quarter, -3), quarter),
    { id: 'to-date', label: 'This fiscal year so far', start: year, end: today },
    span('year', 'This fiscal year', year, nextYear(year, 1)),
    span('last-year', 'Last fiscal year', nextYear(year, -1), year),
  ]
}
