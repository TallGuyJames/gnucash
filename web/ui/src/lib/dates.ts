/** Dates are "YYYY-MM-DD" strings. They have no time zone, so all maths is in UTC. */
const asUtc = (iso: string) => new Date(`${iso}T00:00:00Z`)

export const isIsoDate = (value: string): boolean =>
  /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(asUtc(value).getTime()) && asUtc(value).toISOString().startsWith(value)

/** What is wrong with a date typed for the books. "0026" is a year half typed. */
export const dateProblem = (iso: string): string | undefined =>
  !isIsoDate(iso) ? 'Enter a date.' : iso < '1900' ? 'Enter all four digits of the year.' : undefined

/** Today where the person is, not in UTC. */
export const today = (): string => new Date().toLocaleDateString('sv-SE')

export function addDays(iso: string, days: number): string {
  const date = asUtc(iso)
  date.setUTCDate(date.getUTCDate() + days)
  return date.toISOString().slice(0, 10)
}

const short = new Intl.DateTimeFormat(undefined, { year: 'numeric', month: '2-digit', day: '2-digit', timeZone: 'UTC' })
const moment = new Intl.DateTimeFormat(undefined, { year: 'numeric', month: '2-digit', day: '2-digit', hour: 'numeric', minute: '2-digit' })

export const dateParts = (iso: string): { type: string; value: string }[] =>
  isIsoDate(iso) ? short.formatToParts(asUtc(iso)) : [{ type: 'text', value: iso }]

export function showTime(iso: string): string {
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? iso : moment.format(date)
}
