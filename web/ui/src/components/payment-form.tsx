import { useCallback, useEffect, useMemo, useState } from 'react'

import { canPost, unitName } from '@/lib/accounts'
import { api, ApiError, messageOf, useRequestId } from '@/lib/api'
import { spread, sum, type Side } from '@/lib/business'
import type { OpenItems, Payment } from '@/lib/business-types'
import { dateProblem, today } from '@/lib/dates'
import { useUnsavedWarning } from '@/lib/hooks'
import { compare, parseInput, sign, subtract } from '@/lib/money'
import { useAccounts, useWrite } from '@/lib/queries'
import type { Account } from '@/lib/types'
import { AccountPicker } from './account-picker'
import { DocumentLink } from './business-links'
import { DateInput } from './date-input'
import { DateText } from './date-text'
import { Money, MoneyInput, NamedMoney } from './money'
import { Notice } from './states'
import { toast } from './toast'
import { Button, Field, Input, Tag } from './ui'

const HOLDS_MONEY = new Set(['BANK', 'CASH', 'CREDIT', 'ASSET', 'LIABILITY', 'EQUITY'])

type Row = { id: string; number: string; date: string; due: string | null; late: boolean; balance: string; credit: boolean }

/** Money in or out for one customer or vendor, shared over what is open. Mount again for another one. */
export function PaymentForm({
  side, open, refund, start, onSaved, onCancel,
}: {
  side: Side
  open: OpenItems
  refund: boolean
  /** The document this started from. It is paid in full unless changed. */
  start?: string
  onSaved: (saved: Payment) => void
  onCancel: () => void
}) {
  const { owner } = open
  const { list, byId } = useAccounts()
  const requestId = useRequestId()
  const rows: Row[] = useMemo(
    () =>
      refund
        ? open.credits.filter((c) => c.kind === 'credit_note').map((c) => ({ id: c.id, number: c.number, date: c.date, due: null, late: false, balance: c.available, credit: true }))
        : open.documents.map((d) => ({ id: d.id, number: d.number, date: d.date_posted ?? d.date_opened, due: d.due_date, late: d.status === 'overdue', balance: d.balance, credit: false })),
    [open, refund],
  )
  const first = rows.find((r) => r.id === start)
  const [settled] = useState(start !== undefined && !first)
  const [date, setDate] = useState(today)
  const [account, setAccount] = useState<string | null>(null)
  const [amount, setAmount] = useState(first?.balance ?? '')
  const [moved, setMoved] = useState('')
  const [number, setNumber] = useState('')
  const [memo, setMemo] = useState('')
  const [shares, setShares] = useState<Record<string, string>>(first ? { [first.id]: first.balance } : {})
  /** A typed amount is never changed by the rows, and typed rows are never changed by the amount. */
  const [typed, setTyped] = useState({ amount: false, rows: false })
  const [problems, setProblems] = useState<Record<string, string>>({})
  const [done, setDone] = useState<Payment | null>(null)
  useUnsavedWarning(!done && (typed.amount || typed.rows || Boolean(memo || number)))
  useEffect(() => {
    if (done) onSaved(done)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- runs once, when the payment exists
  }, [done])

  const allow = useCallback((a: Account) => canPost(a) && HOLDS_MONEY.has(a.type) && !a.currency.includes('::'), [])
  // With one bank account there is nothing to choose.
  const banks = list.filter((a) => a.type === 'BANK' && !a.hidden && !a.placeholder && a.currency === owner.currency)
  const accountId = account ?? (banks.length === 1 ? banks[0]!.id : null)
  const other = accountId ? byId.get(accountId)?.currency : undefined
  const foreign = other !== undefined && other !== owner.currency

  // Read as the field shows it: places depend on the currency.
  const read = (text: string) => parseInput(text, owner.currency)

  const changeAmount = (text: string) => {
    setAmount(text)
    setTyped((t) => ({ ...t, amount: text.trim() !== '' }))
    if (typed.rows || refund) return
    // The document this started from comes first, then the oldest.
    setShares(spread(read(text) ?? '0', first ? [first, ...rows.filter((r) => r !== first)] : rows))
  }
  const changeShare = (id: string, text: string) => {
    const next = { ...shares, [id]: text }
    setShares(next)
    setTyped((t) => ({ ...t, rows: true }))
    if (!typed.amount) setAmount(sum(Object.values(next).map(read)))
  }

  const total = read(amount)
  // The list refreshes by itself, so a document chosen here can be paid by somebody else meanwhile.
  const gone = Object.keys(shares).filter((id) => shares[id]?.trim() && !rows.some((r) => r.id === id))
  const used = sum(rows.map((r) => read(shares[r.id] ?? '')))
  const left = total === null ? null : subtract(total, used)

  const save = useWrite(
    (body: Record<string, unknown>) => api<Payment>('POST', '/payments', { body: { ...body, request_id: requestId.idFor(body) } }),
    {
      onSuccess: (saved) => {
        requestId.done()
        toast(refund ? 'Refund saved' : side.paid)
        setDone(saved)
      },
      onError: (error, body) => {
        if (!(error instanceof ApiError) || !error.field) return
        const at = /^documents\.(\d+)/.exec(error.field)
        const id = at && (body.documents as { id: string }[])[+at[1]!]?.id
        setProblems({ [id || error.field]: error.message })
      },
    },
  )

  const submit = () => {
    if (gone.length) {
      setShares(Object.fromEntries(Object.entries(shares).filter(([id]) => !gone.includes(id))))
      setProblems({ amount: `A ${refund ? 'credit note' : side.document} chosen here is no longer open. Check this amount, then save again.` })
      return
    }
    const wrong: Record<string, string> = {}
    const badDate = dateProblem(date)
    if (badDate) wrong.date = badDate
    if (total === null && amount.trim()) wrong.amount = `Enter the amount like 1,250.00, in ${owner.currency}.`
    else if (total === null || sign(total) <= 0) wrong.amount = 'Enter an amount above zero.'
    if (!accountId) wrong.account_id = 'Choose the account the money moved through.'
    if (foreign && !(parseInput(moved, other) && sign(parseInput(moved, other)!) > 0)) wrong.transfer_amount = `Enter the amount in ${unitName(other)}.`
    const documents: { id: string; amount: string }[] = []
    for (const r of rows) {
      const text = shares[r.id]?.trim()
      if (!text) continue
      const share = read(text)
      if (share === null || sign(share) < 0) wrong[r.id] = 'Enter an amount.'
      else if (compare(share, r.balance) > 0) wrong[r.id] = 'This is more than what is left.'
      else if (sign(share) > 0) documents.push({ id: r.id, amount: share })
    }
    if (!wrong.amount && left && sign(left) < 0) wrong.amount = 'The rows below add up to more than this.'
    if (refund && documents.length && left && sign(left) !== 0) wrong.amount = 'This must equal the credit notes chosen below.'
    setProblems(wrong)
    if (Object.keys(wrong).length) return
    save.mutate({
      owner_id: owner.id,
      date,
      amount: total,
      account_id: accountId,
      documents,
      memo: memo.trim(),
      number: number.trim(),
      ...(refund ? { refund: true } : {}),
      ...(foreign ? { transfer_amount: parseInput(moved, other) } : {}),
    })
  }

  const placed = save.error instanceof ApiError && save.error.field && ['date', 'amount', 'account_id', 'transfer_amount'].includes(save.error.field.split('.')[0]!)
  const onRow = save.error instanceof ApiError && /^documents\.\d/.test(save.error.field ?? '')
  const verb = refund ? 'Refund' : 'Pay'

  return (
    <form
      noValidate
      aria-label={refund ? 'Refund' : side.pay}
      className="space-y-5 px-4 py-4"
      onSubmit={(e) => {
        e.preventDefault()
        submit()
      }}
    >
      {settled && !done && (
        <Notice>
          Nothing is left to pay on the {refund ? 'credit note' : side.document} you came from. What you enter here goes to the others, or stays as credit.
        </Notice>
      )}
      {/* The form goes away when the save works, so anything typed meanwhile would be lost. */}
      <fieldset disabled={save.isPending} className="min-w-0 space-y-5">
        <div className="grid gap-x-4 gap-y-3 sm:grid-cols-2 lg:grid-cols-[9rem_9.5rem_minmax(12rem,2fr)_8rem_minmax(9rem,1.5fr)]">
          <Field label={`Amount (${owner.currency})`} error={problems.amount}>
            <MoneyInput autoFocus currency={owner.currency} value={amount} onChange={changeAmount} />
          </Field>
          <Field label="Date" error={problems.date}>
            <DateInput value={date} onChange={setDate} />
          </Field>
          <Field label={refund ? (side.name === 'customer' ? 'Pay from' : 'Deposit to') : side.into} error={problems.account_id}>
            <AccountPicker allow={allow} value={accountId} onChange={(id) => setAccount(id ?? '')} />
          </Field>
          <Field label="Check number">
            <Input value={number} onChange={(e) => setNumber(e.target.value)} />
          </Field>
          <Field label="Memo">
            <Input value={memo} onChange={(e) => setMemo(e.target.value)} />
          </Field>
          {foreign && (
            <Field label={`Amount in ${unitName(other)}`} hint="What the bank account shows." error={problems.transfer_amount}>
              <MoneyInput currency={other} value={moved} onChange={setMoved} />
            </Field>
          )}
        </div>

        {rows.length > 0 ? (
          <table className="ledger w-full max-w-4xl">
            <caption className="pb-1 text-left font-semibold">{refund ? 'Credit notes to pay back' : `Open ${side.documents}, oldest first`}</caption>
            <thead>
              <tr className="border-b border-rule-strong text-left text-sm">
                <th className="py-1.5 pr-3 font-medium">Number</th>
                <th className="hidden py-1.5 pr-3 font-medium sm:table-cell">Date</th>
                {!refund && <th className="hidden py-1.5 pr-3 font-medium sm:table-cell">Due</th>}
                <th className="py-1.5 pr-3 text-right font-medium">Left</th>
                <th className="w-36 py-1.5 text-right font-medium">{verb}</th>
                <th className="w-16" aria-label="Actions" />
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className="border-b border-rule align-top">
                  <td className="py-2 pr-3">
                    <DocumentLink kind={side.document} id={r.id}>
                      {r.number}
                    </DocumentLink>
                    {r.late && (
                      <span className="ml-2">
                        <Tag tone="caution">Overdue</Tag>
                      </span>
                    )}
                  </td>
                  <td className="hidden py-2 pr-3 sm:table-cell">
                    <DateText date={r.date} />
                  </td>
                  {!refund && <td className="hidden py-2 pr-3 sm:table-cell">{r.due && <DateText date={r.due} />}</td>}
                  <td className="py-2 pr-3 text-right">
                    <NamedMoney value={r.balance} currency={owner.currency} />
                  </td>
                  <td className="py-1.5">
                    <MoneyInput
                      aria-label={`${verb} ${r.number}`}
                      aria-invalid={problems[r.id] ? true : undefined}
                      currency={owner.currency}
                      value={shares[r.id] ?? ''}
                      onChange={(text) => changeShare(r.id, text)}
                    />
                    {problems[r.id] && <p className="pt-1 text-sm text-negative">{problems[r.id]}</p>}
                  </td>
                  <td className="py-1.5 pl-2">
                    <Button size="sm" aria-label={`All of ${r.number}`} onClick={() => changeShare(r.id, r.balance)}>
                      All
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="text-ink-soft">
            {refund ? `This gives back payments that no ${side.document} has used.` : `There are no open ${side.documents}. The whole amount will stay as credit for ${owner.name}.`}
          </p>
        )}
      </fieldset>

      {rows.length > 0 && !refund && left && sign(left) > 0 && (
        <Notice tone="info">
          <Money value={left} currency={owner.currency} /> {owner.currency} will stay as credit for {owner.name}, to use on a later {side.document}.
        </Notice>
      )}
      {refund && rows.length > 0 && open.credits.some((c) => c.kind === 'payment') && (
        <p className="text-ink-soft">To give back an unused payment instead, leave these rows empty and type the amount.</p>
      )}
      {save.error && !placed && !onRow && (
        <Notice tone="danger">
          {messageOf(save.error)}
          {save.error instanceof ApiError && save.error.unconfirmed && ' If you save again, it will not be entered twice.'}
        </Notice>
      )}
      <div className="flex gap-2">
        <Button type="submit" variant="primary" busy={save.isPending}>
          {refund ? 'Save refund' : 'Save payment'}
        </Button>
        <Button onClick={onCancel}>Cancel</Button>
      </div>
    </form>
  )
}
