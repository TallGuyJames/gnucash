import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { api, ApiError, messageOf } from '@/lib/api'
import { documentTitle, sideOf, useOpenItems, useTerms } from '@/lib/business'
import type { BusinessDocument, Credit } from '@/lib/business-types'
import { dateProblem, isIsoDate } from '@/lib/dates'
import { sign } from '@/lib/money'
import { useAccounts, useWrite } from '@/lib/queries'
import { outdatedMessage, useRefreshWhenOutdated } from '@/lib/use-refresh'
import { DateInput } from './date-input'
import { DateText } from './date-text'
import { FormDialog } from './dialog'
import { Money, NamedMoney } from './money'
import { toast } from './toast'
import { Checkbox, Field, Select } from './ui'

/** Posting puts the document into the accounts and starts the clock on its due date. */
export function PostDialog({ document: d, onClose }: { document: BusinessDocument; onClose: () => void }) {
  const side = sideOf(d.kind)
  const [date, setDate] = useState(d.date_opened)
  const [due, setDue] = useState<string | null>(null)
  const [account, setAccount] = useState('')
  const [useCredit, setUseCredit] = useState(true)
  const terms = useTerms().data?.find((t) => t.id === d.terms_id)
  const byTerms = useQuery({
    queryKey: ['terms', d.terms_id, date],
    queryFn: () => api<{ due_date: string }>('GET', `/terms/${d.terms_id}/due_date`, { params: { date } }),
    enabled: d.terms_id !== null && isIsoDate(date) && !d.credit_note,
  })
  const open = useOpenItems(side, d.owner_id).data
  const accounts = useAccounts().list.filter((a) => a.type === side.accountType && a.currency === d.currency && !a.placeholder && !a.hidden)
  const hasCredit = !d.credit_note && (open?.credits.length ?? 0) > 0
  const dueDate = due ?? (d.terms_id ? byTerms.data?.due_date : date) ?? ''

  const refresh = useRefreshWhenOutdated()
  const post = useWrite(
    () =>
      api<BusinessDocument>('POST', `/${side.documents}/${d.id}/post`, {
        body: {
          version: d.version,
          date,
          // Left out, the terms decide.
          ...(due !== null && !d.credit_note ? { due_date: due } : {}),
          ...(accounts.length > 1 ? { account_id: account || accounts[0]!.id } : {}),
          ...(hasCredit && useCredit ? { apply_credit: true } : {}),
        },
      }),
    {
      onSuccess: (saved) => {
        toast(`${documentTitle(saved)} ${saved.number} posted`)
        onClose()
      },
      onError: refresh,
    },
  )
  const field = post.error instanceof ApiError ? post.error.field : null
  const [wrong, setWrong] = useState<Record<string, string | undefined>>({})
  const at = (name: string) => wrong[name] ?? (field === name ? messageOf(post.error) : undefined)
  const submit = () => {
    const found = { date: dateProblem(date), due_date: due === null || d.credit_note ? undefined : dateProblem(due) }
    setWrong(found)
    if (!found.date && !found.due_date) post.mutate(undefined)
  }

  return (
    <FormDialog
      open
      onClose={onClose}
      title={`Post ${documentTitle(d).toLowerCase()} ${d.number}`}
      description={
        <>
          This enters <Money value={d.total} currency={d.currency} /> {d.currency} in the accounts for {d.owner_name}. To change it after that, unpost it first.
        </>
      }
      submitLabel="Post"
      busy={post.isPending}
      onSubmit={submit}
      // A field that is not on screen cannot show its own problem, such as no account in this currency.
      error={field === 'date' || (field === 'due_date' && !d.credit_note) || (field === 'account_id' && accounts.length > 1) ? undefined : outdatedMessage(post.error)}
    >
      <div className="grid grid-cols-2 gap-3">
        <Field label="Date" error={at('date')}>
          <DateInput autoFocus value={date} onChange={setDate} />
        </Field>
        {!d.credit_note && (
          <Field label="Due" error={at('due_date')} hint={due === null && terms ? terms.name : undefined}>
            <DateInput value={dueDate} onChange={setDue} />
          </Field>
        )}
      </div>
      {accounts.length > 1 && (
        <Field label={side.name === 'customer' ? 'Receivable account' : 'Payable account'} error={at('account_id')}>
          <Select value={account || accounts[0]!.id} onChange={(e) => setAccount(e.target.value)}>
            {accounts.map((a) => (
              <option key={a.id} value={a.id}>
                {a.full_name}
              </option>
            ))}
          </Select>
        </Field>
      )}
      {hasCredit && <Checkbox label={`Use the credit ${d.owner_name} already has`} checked={useCredit} onChange={(e) => setUseCredit(e.target.checked)} />}
    </FormDialog>
  )
}

/** Set earlier payments and credit notes against a posted invoice or bill. */
export function CreditDialog({ document: d, credits, onClose }: { document: BusinessDocument; credits: Credit[]; onClose: () => void }) {
  const side = sideOf(d.kind)
  const [off, setOff] = useState<string[]>([])
  const chosen = credits.filter((c) => !off.includes(c.id))
  const refresh = useRefreshWhenOutdated()
  const apply = useWrite(
    () => api<BusinessDocument>('POST', `/${side.documents}/${d.id}/apply_credit`, { body: { credit_ids: chosen.map((c) => c.id) } }),
    { onSuccess: () => (toast('Credit used'), onClose()), onError: refresh },
  )
  return (
    <FormDialog
      open
      onClose={onClose}
      title="Use credit"
      description="The oldest is used first. What this document does not need stays as credit."
      submitLabel="Use credit"
      busy={apply.isPending}
      error={outdatedMessage(apply.error) ?? (chosen.length ? undefined : 'Choose at least one credit.')}
      onSubmit={() => chosen.length && apply.mutate(undefined)}
    >
      <ul className="ledger space-y-2">
        {credits.map((c) => (
          <li key={c.id} className="flex items-baseline justify-between gap-3">
            <Checkbox
              checked={!off.includes(c.id)}
              onChange={(e) => setOff((o) => (e.target.checked ? o.filter((id) => id !== c.id) : [...o, c.id]))}
              label={
                <>
                  {c.kind === 'credit_note' ? 'Credit note' : 'Payment'} {c.number}, <DateText date={c.date} />
                </>
              }
            />
            <NamedMoney value={c.available} currency={d.currency} />
          </li>
        ))}
      </ul>
    </FormDialog>
  )
}

export const usableCredits = (d: BusinessDocument, credits: Credit[] | undefined): Credit[] =>
  d.date_posted && !d.credit_note && sign(d.balance) > 0 ? (credits ?? []).filter((c) => c.account_id === d.posted_account_id) : []
