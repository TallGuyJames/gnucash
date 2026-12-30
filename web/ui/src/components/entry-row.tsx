import { useMemo, useRef, useState, type FormEvent } from 'react'

import { typeInfo } from '@/lib/accounts'
import { api, ApiError, messageOf, useRequestId } from '@/lib/api'
import { today } from '@/lib/dates'
import { useUnsavedWarning } from '@/lib/hooks'
import { useAccounts, useWrite } from '@/lib/queries'
import { blankLine, finish, movesNothing, type Draft, type Problems } from '@/lib/splits'
import type { Account, RegisterRow, Transaction } from '@/lib/types'
import { AccountPicker } from './account-picker'
import { DateInput } from './date-input'
import { MoneyInput } from './money'
import { toast } from './toast'
import { Button, Field, Input } from './ui'

const FORM = 'quick-entry'

type Props = {
  account: Account
  /** Rows already on screen, used to suggest descriptions and the account used last time. */
  recent: RegisterRow[]
  /** Hand over to the full editor, with whatever has been typed. */
  onSplit: (draft: Draft) => void
}

function useQuickEntry({ account, recent, onSplit }: Props) {
  const { byId } = useAccounts()
  const requestId = useRequestId()
  const first = useRef<HTMLInputElement>(null)
  const empty = { num: '', description: '', other: null as string | null, debit: '', credit: '' }
  const [date, writeDate] = useState(today)
  const [typed, setTyped] = useState(empty)
  const [problems, setProblems] = useState<Problems>({ lines: {} })
  // While a save is on its way the row stays as it was sent. Anything typed now would vanish with it.
  const set = (change: Partial<typeof empty>) => !add.isPending && setTyped((t) => ({ ...t, ...change }))
  const setDate = (iso: string) => !add.isPending && writeDate(iso)
  useUnsavedWarning(Object.values(typed).some(Boolean), { staysOpen: true })

  const draft = (): Draft => {
    const here = blankLine({ account_id: account.id, debit: typed.debit, credit: typed.credit })
    const there = blankLine({ account_id: typed.other, debit: typed.credit, credit: typed.debit })
    return { date, num: typed.num, description: typed.description, notes: '', currency: account.currency, lines: [here, there] }
  }

  const add = useWrite(
    (d: Draft) => {
      const { body } = finish(d, byId)
      return api<Transaction>('POST', '/transactions', { body: { ...body, request_id: requestId.idFor(body) } })
    },
    {
      onSuccess: () => {
        requestId.done()
        // Same date, next slip of paper. Move first: leaving a field tidies it, which would
        // put this amount back into the row that was just cleared.
        first.current?.focus()
        setTyped(empty)
        setProblems({ lines: {} })
        toast('Transaction added')
      },
    },
  )

  const descriptions = useMemo(() => [...new Set(recent.map((r) => r.transaction.description).filter(Boolean))].slice(0, 200), [recent])

  /** Like last time: a known description brings its account along. */
  const recall = () => {
    const wanted = typed.description.trim().toLowerCase()
    if (!wanted || typed.other) return
    const last = recent.find((r) => r.transaction.description.toLowerCase() === wanted && r.transaction.splits.length === 2)
    const other = last?.transaction.splits.find((s) => s.id !== last.split_id)?.account_id
    if (other && byId.get(other)?.hidden === false) set({ other })
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const d = draft()
    const { body, problems: found } = finish(d, byId)
    const [here, there] = d.lines
    // Two currencies need two amounts, and only the full editor has room for both.
    if (there && found.lines[there.key]?.amount) return onSplit(d)
    if (body && movesNothing(body)) {
      setProblems({ lines: { here: { value: 'Enter an amount above zero.' } } })
      return
    }
    setProblems({ ...found, lines: { here: found.lines[here!.key] ?? {}, there: found.lines[there!.key] ?? {} } })
    if (body) add.mutate(d)
  }

  const here = problems.lines.here
  const there = problems.lines.there
  const message =
    problems.date ??
    (there?.account ? 'Choose the other account.' : undefined) ??
    here?.value ??
    here?.account ??
    problems.form ??
    (add.error
      ? messageOf(add.error) + (add.error instanceof ApiError && add.error.unconfirmed ? ' If you add it again, it will not be entered twice.' : '')
      : undefined)

  return {
    date, setDate, typed, set, first, descriptions, recall, submit, message, busy: add.isPending,
    bad: { date: Boolean(problems.date), other: Boolean(there?.account), amount: Boolean(here?.value) },
    split: () => onSplit(draft()),
  }
}

/** First row of the register: date, number, description, account, amount, Enter. */
export function EntryRow(props: Props & { columns: number; hidden?: boolean }) {
  const { account } = props
  const q = useQuickEntry(props)
  const { debit, credit } = typeInfo(account.type)
  const bad = (yes: boolean) => (yes ? true : undefined)
  return (
    <>
      <tr hidden={props.hidden} className="border-b border-rule bg-band align-top">
        <td className="py-2 pl-4 pr-1">
          <DateInput ref={q.first} form={FORM} aria-label="Date" aria-invalid={bad(q.bad.date)} value={q.date} onChange={q.setDate} className="w-[8.25rem] xl:w-[8.75rem]" />
        </td>
        <td className="px-1 py-2">
          <Input form={FORM} aria-label="Number" value={q.typed.num} onChange={(e) => q.set({ num: e.target.value })} className="w-14 xl:w-16" />
        </td>
        <td className="px-1 py-2">
          <Input
            form={FORM}
            aria-label="Description"
            placeholder="Description"
            list={`${FORM}-descriptions`}
            value={q.typed.description}
            onChange={(e) => q.set({ description: e.target.value })}
            onBlur={q.recall}
          />
        </td>
        <td className="px-1 py-2" colSpan={2}>
          <AccountPicker form={FORM} aria-label="Other account" aria-invalid={bad(q.bad.other)} value={q.typed.other} onChange={(other) => q.set({ other })} />
        </td>
        <td className="px-1 py-2">
          <MoneyInput
            form={FORM}
            aria-label={debit}
            placeholder={debit}
            aria-invalid={bad(q.bad.amount)}
            currency={account.currency}
            value={q.typed.debit}
            onChange={(v) => q.set(v ? { debit: v, credit: '' } : { debit: v })}
          />
        </td>
        <td className="px-1 py-2">
          <MoneyInput
            form={FORM}
            aria-label={credit}
            placeholder={credit}
            aria-invalid={bad(q.bad.amount)}
            currency={account.currency}
            value={q.typed.credit}
            onChange={(v) => q.set(v ? { credit: v, debit: '' } : { credit: v })}
          />
        </td>
        <td className="py-2 pl-1 pr-4">
          <span className="flex justify-end gap-1.5">
            <Button type="submit" form={FORM} variant="primary" className="h-8 px-3" busy={q.busy}>
              Add
            </Button>
            <Button className="h-8 px-3" onClick={q.split} title="Divide this over several accounts">
              Split
            </Button>
          </span>
        </td>
      </tr>
      {q.message && (
        <tr hidden={props.hidden} className="bg-band">
          <td colSpan={props.columns} role="alert" className="px-4 pb-2 text-negative">
            {q.message}
          </td>
        </tr>
      )}
      <tr className="hidden">
        <td>
          <form id={FORM} onSubmit={q.submit} noValidate aria-label="Quick entry" />
          <datalist id={`${FORM}-descriptions`}>
            {q.descriptions.map((d) => (
              <option key={d} value={d} />
            ))}
          </datalist>
        </td>
      </tr>
    </>
  )
}

/** The same entry, stacked for a phone. */
export function EntryForm(props: Props) {
  const { account } = props
  const q = useQuickEntry(props)
  const { debit, credit } = typeInfo(account.type)
  return (
    <form onSubmit={q.submit} noValidate aria-label="Quick entry" className="space-y-3 px-4 py-4">
      <div className="grid grid-cols-2 gap-3">
        <Field label="Date">
          <DateInput ref={q.first} value={q.date} onChange={q.setDate} />
        </Field>
        <Field label="Number">
          <Input value={q.typed.num} onChange={(e) => q.set({ num: e.target.value })} />
        </Field>
      </div>
      <Field label="Description">
        <Input value={q.typed.description} onChange={(e) => q.set({ description: e.target.value })} onBlur={q.recall} />
      </Field>
      <Field label="Other account">
        <AccountPicker value={q.typed.other} onChange={(other) => q.set({ other })} />
      </Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label={debit}>
          <MoneyInput currency={account.currency} value={q.typed.debit} onChange={(v) => q.set(v ? { debit: v, credit: '' } : { debit: v })} />
        </Field>
        <Field label={credit}>
          <MoneyInput currency={account.currency} value={q.typed.credit} onChange={(v) => q.set(v ? { credit: v, debit: '' } : { credit: v })} />
        </Field>
      </div>
      {q.message && (
        <p role="alert" className="text-negative">
          {q.message}
        </p>
      )}
      <div className="flex gap-2">
        <Button type="submit" variant="primary" busy={q.busy}>
          Add transaction
        </Button>
        <Button onClick={q.split}>Split</Button>
      </div>
    </form>
  )
}
