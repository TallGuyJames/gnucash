import { absolute, add, currencyPlaces, equal, isZero, negate, parseInput, sign, withPlaces, type Decimal } from './money'
import { isIsoDate } from './dates'
import { unitName } from './accounts'
import type { Account, Reconcile, Transaction } from './types'

/** What the split editor holds while someone types. Amounts are raw text until saved. */
export type Line = {
  key: string
  /** Set when this line already exists in the book. */
  id?: string
  account_id: string | null
  memo: string
  action: string
  debit: string
  credit: string
  /** In the account's own currency. Used only when that differs from the transaction's. */
  amount: string
  reconcile: Reconcile
}

export type Draft = {
  date: string
  num: string
  description: string
  notes: string
  currency: string
  lines: Line[]
}

let counter = 0
export const blankLine = (preset: Partial<Line> = {}): Line => ({
  key: `line-${++counter}`,
  account_id: null,
  memo: '',
  action: '',
  debit: '',
  credit: '',
  amount: '',
  reconcile: 'n',
  ...preset,
})

export const debitCredit = (value: Decimal): Pick<Line, 'debit' | 'credit'> =>
  sign(value) < 0 ? { debit: '', credit: negate(value) } : { debit: value, credit: '' }

export const draftFrom = (t: Transaction): Draft => ({
  date: t.date,
  num: t.num,
  description: t.description,
  notes: t.notes,
  currency: t.currency,
  lines: t.splits.map((s) =>
    blankLine({
      id: s.id,
      account_id: s.account_id,
      memo: s.memo,
      action: s.action,
      reconcile: s.reconcile,
      amount: isZero(s.value) ? s.amount : absolute(s.amount),
      ...debitCredit(s.value),
    }),
  ),
})

export const isBlank = (l: Line): boolean => !l.id && !l.account_id && !l.memo && !l.debit.trim() && !l.credit.trim()

/** Debit positive, credit negative. Null while nothing readable has been typed. */
export function lineValue(line: Line, currency?: string): Decimal | null {
  const debit = line.debit.trim() ? parseInput(line.debit, currency) : null
  const credit = line.credit.trim() ? parseInput(line.credit, currency) : null
  if (line.debit.trim() && line.credit.trim()) return debit && credit ? add(debit, negate(credit)) : null
  return debit ?? (credit === null ? null : negate(credit))
}

/** What is still missing to reach zero. Positive means there is too much debit. */
export const imbalance = (lines: Line[], currency?: string): Decimal => add(...lines.map((l) => lineValue(l, currency) ?? '0'))

/** Put the remaining difference on one line, on top of whatever that line already holds. */
export function absorb(lines: Line[], key: string, currency: string): Line[] {
  const rest = add(...lines.filter((l) => l.key !== key).map((l) => lineValue(l, currency) ?? '0'))
  const needed = negate(rest)
  const value = withPlaces(needed, currencyPlaces(currency)) ?? needed
  return lines.map((l) => (l.key === key ? { ...l, ...(isZero(value) ? { debit: '', credit: '' } : debitCredit(value)) } : l))
}

export type Problems = { form?: string; date?: string; lines: Record<string, { account?: string; value?: string; amount?: string }> }

export const hasProblems = (p: Problems): boolean => Boolean(p.form || p.date || Object.keys(p.lines).length)

export type TransactionBody = {
  date: string
  num: string
  description: string
  notes: string
  currency: string
  splits: { id?: string; account_id: string; memo: string; action: string; value: Decimal; amount: Decimal }[]
}

/** Check everything, and build the request only if all of it is right. */
export function finish(draft: Draft, accounts: ReadonlyMap<string, Account>): { body: TransactionBody | null; problems: Problems } {
  const problems: Problems = { lines: {} }
  const splits: TransactionBody['splits'] = []
  const places = currencyPlaces(draft.currency)
  const used = draft.lines.filter((l) => !isBlank(l))

  if (!isIsoDate(draft.date)) problems.date = 'Enter a date.'
  else if (draft.date < '1900') problems.date = 'Enter all four digits of the year.'

  for (const line of used) {
    const wrong: Problems['lines'][string] = {}
    const account = line.account_id ? accounts.get(line.account_id) : undefined
    if (!account) wrong.account = 'Choose an account.'
    else if (account.placeholder && !line.id) wrong.account = 'This account only groups others. Choose one below it.'

    const raw = lineValue(line, draft.currency)
    let value: Decimal | null = null
    if (raw === null) {
      wrong.value = line.debit.trim() || line.credit.trim() ? 'Enter an amount such as 1,250.00.' : 'Enter an amount.'
    } else {
      value = withPlaces(raw, places)
      if (value === null) wrong.value = `${draft.currency} amounts have ${places} decimal places.`
    }

    let amount = value
    if (account && value !== null && account.currency !== draft.currency) {
      const typed = parseInput(line.amount, account.currency)
      if (typed === null) wrong.amount = `Enter the amount in ${unitName(account.currency)}.`
      else if (isZero(value)) amount = typed
      else amount = sign(value) < 0 ? negate(absolute(typed)) : absolute(typed)
    }

    if (Object.keys(wrong).length) problems.lines[line.key] = wrong
    else if (account && value !== null && amount !== null) {
      splits.push({ ...(line.id ? { id: line.id } : {}), account_id: account.id, memo: line.memo, action: line.action, value, amount })
    }
  }

  if (used.length < 2) problems.form = 'A transaction needs at least two lines.'
  else if (!isZero(imbalance(used, draft.currency))) problems.form = 'Debits and credits must be equal before this can be saved.'

  if (hasProblems(problems)) return { body: null, problems }
  const { date, num, description, notes, currency } = draft
  return { body: { date, num: num.trim(), description: description.trim(), notes, currency, splits }, problems }
}

/**
 * Does the saved transaction already say what was sent? Then an earlier save did land, although its
 * answer was lost, and the newer version is our own and not somebody else's.
 */
export function alreadyHolds(saved: Transaction, sent: Omit<TransactionBody, 'currency'>): boolean {
  if (saved.void || saved.splits.length !== sent.splits.length) return false
  if (saved.date !== sent.date || saved.num !== sent.num || saved.description !== sent.description || saved.notes !== sent.notes) return false
  const left = [...saved.splits]
  return sent.splits.every((s) => {
    const at = left.findIndex(
      (o) =>
        (!s.id || s.id === o.id) && o.account_id === s.account_id && o.memo === s.memo && o.action === s.action && equal(o.value, s.value) && equal(o.amount, s.amount),
    )
    if (at >= 0) left.splice(at, 1)
    return at >= 0
  })
}

/** Nothing moves: no value, and no units of a security or other currency either. */
export const movesNothing = (body: TransactionBody): boolean => body.splits.every((s) => isZero(s.value) && isZero(s.amount))

export const touchesReconciled = (t: Transaction): boolean => t.splits.some((s) => s.reconcile === 'y' || s.reconcile === 'f')
