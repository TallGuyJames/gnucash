import { add, sign, type Decimal } from './money'
import type { Account } from './types'
import { blankLine, debitCredit, finish, type Draft, type Problems } from './splits'

export type Frequency =
  | 'once' | 'daily' | 'weekly' | 'twice_monthly' | 'monthly' | 'end_of_month' | 'quarterly' | 'yearly'
  /** Made in the desktop program, and none of the above. */
  | 'custom'
export type Weekend = 'keep' | 'before' | 'after'

/** An amount is null when the desktop program would ask for it each time. */
export type TemplateSplit = { account_id: string; account_name: string; memo: string; action: string; value: Decimal | null }

export type Schedule = {
  frequency: Frequency
  interval: number
  /** For twice a month. 31 stands for the last day. */
  days: number[] | null
  weekend: Weekend
  start_date: string
  end_date: string | null
  count: number | null
}

export type Scheduled = Schedule & {
  id: string
  name: string
  enabled: boolean
  auto_create: boolean
  create_days_before: number
  remind_days_before: number
  description: string
  num: string
  notes: string
  currency: string | null
  splits: TemplateSplit[]
  schedule_text: string
  last_date: string | null
  next_date: string | null
  remaining: number | null
  problem: string | null
  version: string
}

export type Occurrence = {
  scheduled_id: string
  name: string
  date: string
  number: number
  due: boolean
  auto_create: boolean
  description: string
  currency: string | null
  splits: TemplateSplit[]
  problem: string | null
}

export const FREQUENCIES: [Exclude<Frequency, 'custom'>, string][] = [
  ['once', 'Once'],
  ['daily', 'Every day'],
  ['weekly', 'Every week'],
  ['twice_monthly', 'Twice a month'],
  ['monthly', 'Every month'],
  ['end_of_month', 'Last day of the month'],
  ['quarterly', 'Every quarter'],
  ['yearly', 'Every year'],
]

/** What one step of "every N ..." is called. Only these can be stretched. */
export const STEPS: Partial<Record<Frequency, [string, string]>> = {
  daily: ['day', 'days'], weekly: ['week', 'weeks'], monthly: ['month', 'months'], end_of_month: ['month', 'months'], yearly: ['year', 'years'],
}
export const canMoveWeekend = (f: Frequency): boolean => !['once', 'daily', 'weekly', 'custom'].includes(f)

const utc = (iso: string) => new Date(`${iso}T00:00:00Z`)
const words = (options: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat('en-US', { ...options, timeZone: 'UTC' })
const weekday = words({ weekday: 'long' })
const monthDay = words({ month: 'long', day: 'numeric' })
const full = words({ month: 'long', day: 'numeric', year: 'numeric' })
const withWeekday = words({ weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })

export const longDate = (iso: string): string => full.format(utc(iso))
export const dayAndDate = (iso: string): string => withWeekday.format(utc(iso))

export function ordinal(n: number): string {
  const teen = n % 100 >= 11 && n % 100 <= 13
  return `${n}${teen ? 'th' : (['th', 'st', 'nd', 'rd'][n % 10] ?? 'th')}`
}

const dayName = (day: number) => (day === 31 ? 'last day' : ordinal(day))

/** "Every 2 weeks on Monday, until March 1, 2027". */
export function describe(s: Schedule, fallback = ''): string {
  if (s.frequency === 'custom') return fallback
  const day = utc(s.start_date).getUTCDate()
  const step = STEPS[s.frequency]
  const every = step ? (s.interval === 1 ? `Every ${step[0]}` : `Every ${s.interval} ${step[1]}`) : ''
  const short = day > 28 ? ', or the last day of a shorter month' : ''
  let text: string
  switch (s.frequency) {
    case 'once':
      return `Once, on ${longDate(s.start_date)}`
    case 'daily':
      text = every
      break
    case 'weekly':
      text = `${every} on ${weekday.format(utc(s.start_date))}`
      break
    case 'twice_monthly': {
      const [a = 1, b = 15] = [...(s.days ?? [])].sort((x, y) => x - y)
      text = `Every month on the ${dayName(a)} and the ${dayName(b)}`
      break
    }
    case 'monthly':
      text = `${every} on the ${ordinal(day)}${short}`
      break
    case 'end_of_month':
      text = `${every} on the last day`
      break
    case 'quarterly':
      text = `Every 3 months on the ${ordinal(day)}${short}`
      break
    case 'yearly':
      text = `${every} on ${monthDay.format(utc(s.start_date))}${s.start_date.endsWith('-02-29') ? ', or February 28 outside leap years' : ''}`
  }
  if (s.weekend === 'before') text += '. On a weekend, the Friday before'
  if (s.weekend === 'after') text += '. On a weekend, the Monday after'
  if (s.end_date) text += `${s.weekend === 'keep' ? ', until' : '. Ends'} ${longDate(s.end_date)}`
  if (s.count) text += `${s.weekend === 'keep' ? ',' : '.'} ${s.count === 1 ? 'once' : `${s.count} times`}${s.weekend === 'keep' ? '' : ' in all'}`
  return text
}

/** Total of the debit lines, or null if an amount is missing. */
export const sizeOf = (splits: TemplateSplit[]): Decimal | null =>
  splits.some((s) => s.value === null) ? null : add('0', ...splits.map((s) => s.value!).filter((v) => sign(v) > 0))

// Review

export type Choice = 'post' | 'skip' | 'later'
export const keyOf = (o: Pick<Occurrence, 'scheduled_id' | 'date'>): string => `${o.scheduled_id} ${o.date}`

export type Reviewed = { item: Occurrence; choice: Choice; /** The date that is left for later, which holds this one back. */ waitsFor: string | null }

/**
 * What will happen to each item. The engine deals with one schedule strictly oldest first,
 * so once an occurrence is left for later, all later ones of that schedule wait too.
 */
export function review(items: Occurrence[], chosen: ReadonlyMap<string, Choice>): Reviewed[] {
  const held = new Map<string, string>()
  return items.map((item) => {
    const waitsFor = held.get(item.scheduled_id) ?? null
    const picked = chosen.get(keyOf(item)) ?? (item.problem ? 'later' : 'post')
    const choice: Choice = waitsFor ? 'later' : picked === 'post' && item.problem ? 'later' : picked
    if (choice === 'later' && !waitsFor) held.set(item.scheduled_id, item.date)
    return { item, choice, waitsFor }
  })
}

export const toSend = (rows: Reviewed[]) =>
  rows.flatMap(({ item, choice }) => (choice === 'later' ? [] : [{ scheduled_id: item.scheduled_id, date: item.date, action: choice }]))

export function actionLabel(rows: Reviewed[]): string {
  const posts = rows.filter((r) => r.choice === 'post').length
  const skips = rows.filter((r) => r.choice === 'skip').length
  if (posts && skips) return `Post ${posts} and skip ${skips}`
  if (skips) return `Skip ${skips}`
  return posts ? `Post ${posts}` : 'Nothing chosen'
}

// Editor

export type Form = Omit<Schedule, 'interval' | 'days' | 'end_date' | 'count'> & {
  name: string
  interval: string
  firstDay: string
  secondDay: string
  ends: 'never' | 'date' | 'count'
  end_date: string
  count: string
  auto_create: boolean
  create_days_before: string
  /** Description, number, notes and lines of the transaction it makes. Its date is not used. */
  draft: Draft
}

export const emptyForm = (currency: string, start: string): Form => ({
  name: '', frequency: 'monthly', interval: '1', firstDay: '1', secondDay: '15', weekend: 'keep', start_date: start, ends: 'never', end_date: '',
  count: '12', auto_create: false, create_days_before: '0',
  draft: { date: start, num: '', description: '', notes: '', currency, lines: [blankLine(), blankLine()] },
})

export const formFrom = (s: Scheduled, currency: string): Form => ({
  name: s.name, frequency: s.frequency, interval: `${s.interval}`, firstDay: `${s.days?.[0] ?? 1}`, secondDay: `${s.days?.[1] ?? 15}`,
  weekend: s.weekend, start_date: s.start_date, ends: s.end_date ? 'date' : s.count ? 'count' : 'never', end_date: s.end_date ?? '',
  count: `${s.count ?? 12}`, auto_create: s.auto_create, create_days_before: `${s.create_days_before}`,
  draft: {
    date: s.start_date, num: s.num, description: s.description, notes: s.notes, currency: s.currency ?? currency,
    lines: s.splits.map((l) => blankLine({ account_id: l.account_id, memo: l.memo, action: l.action, ...(l.value === null ? {} : debitCredit(l.value)) })),
  },
})

export const whole = (text: string): number | null => (/^\d{1,4}$/.test(text.trim()) ? parseInt(text, 10) : null)

type FormProblems = Partial<Record<'name' | 'interval' | 'days' | 'start_date' | 'end_date' | 'count' | 'create_days_before', string>>

/** The schedule part alone, or what is wrong with it. Used for the preview too. */
export function readSchedule(f: Form): { schedule: Partial<Schedule>; problems: FormProblems } {
  const problems: FormProblems = {}
  const schedule: Partial<Schedule> = { start_date: f.start_date }
  if (!f.start_date) problems.start_date = 'Enter a date.'
  if (f.frequency !== 'custom') {
    schedule.frequency = f.frequency
    schedule.weekend = canMoveWeekend(f.frequency) ? f.weekend : 'keep'
    const interval = STEPS[f.frequency] ? whole(f.interval) : 1
    if (!interval || interval > 99) problems.interval = 'Enter a number from 1 to 99.'
    else schedule.interval = interval
    if (f.frequency === 'twice_monthly') {
      if (f.firstDay === f.secondDay) problems.days = 'Choose two different days.'
      schedule.days = [whole(f.firstDay) ?? 1, whole(f.secondDay) ?? 15]
    } else schedule.days = null
  }
  schedule.end_date = null
  schedule.count = null
  if (f.frequency !== 'once' && f.ends === 'date') {
    if (!f.end_date) problems.end_date = 'Enter a date.'
    else if (f.start_date && f.end_date < f.start_date) problems.end_date = 'This is before the first date.'
    else schedule.end_date = f.end_date
  }
  if (f.frequency !== 'once' && f.ends === 'count') {
    const count = whole(f.count)
    if (!count) problems.count = 'Enter how many times.'
    else schedule.count = count
  }
  return { schedule, problems }
}

export type ScheduledBody = Partial<Schedule> & {
  name: string
  auto_create: boolean
  create_days_before: number
  description: string
  num: string
  notes: string
  currency: string
  splits: { account_id: string; memo: string; action: string; value: Decimal }[]
}

/** Check everything, and build the request only if all of it is right. */
export function readForm(f: Form, accounts: ReadonlyMap<string, Account>): { body: ScheduledBody | null; problems: FormProblems; lines: Problems } {
  const { schedule, problems } = readSchedule(f)
  if (!f.name.trim()) problems.name = 'Enter a name.'
  const ahead = whole(f.create_days_before)
  if (ahead === null || ahead > 365) problems.create_days_before = 'Enter a number from 0 to 365.'
  const { body, problems: lines } = finish({ ...f.draft, date: f.start_date || '2000-01-01' }, accounts)
  if (!body || ahead === null || Object.keys(problems).length) return { body: null, problems, lines }
  return {
    problems, lines,
    body: {
      ...schedule, name: f.name.trim(), auto_create: f.auto_create, create_days_before: ahead, description: body.description, num: body.num,
      notes: body.notes, currency: body.currency,
      splits: body.splits.map(({ account_id, memo, action, value }) => ({ account_id, memo, action, value })),
    },
  }
}

/** Only what differs from the version that was opened. */
export function changesTo(before: ScheduledBody | null, after: ScheduledBody): Partial<ScheduledBody> {
  if (!before) return after
  return Object.fromEntries(Object.entries(after).filter(([k, v]) => JSON.stringify(before[k as keyof ScheduledBody]) !== JSON.stringify(v)))
}

