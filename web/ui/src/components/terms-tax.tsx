import { Plus, X } from 'lucide-react'
import { useState, type ReactNode } from 'react'

import { canPost } from '@/lib/accounts'
import { api, ApiError, useRequestId } from '@/lib/api'
import { short, useTaxTables, useTerms } from '@/lib/business'
import type { TaxTable, Terms } from '@/lib/business-types'
import { patch } from '@/lib/landed'
import { isZero, parseInput } from '@/lib/money'
import { useWrite } from '@/lib/queries'
import { outdatedMessage, useRefreshWhenOutdated } from '@/lib/use-refresh'
import { AccountPicker } from './account-picker'
import { FormDialog } from './dialog'
import { Sheet } from './page'
import { QueryState } from './states'
import { toast } from './toast'
import { Button, Field, Input, Select } from './ui'

const whole = (text: string) => (/^\d{1,4}$/.test(text.trim()) ? parseInt(text, 10) : null)

export function TermsAndTaxes() {
  const terms = useTerms()
  const taxes = useTaxTables()
  const [editing, setEditing] = useState<{ terms?: Terms | null; tax?: TaxTable | null }>({})
  const close = () => setEditing({})
  return (
    <>
      <List title="Payment terms" add="Add terms" onAdd={() => setEditing({ terms: null })}>
        <QueryState query={terms}>
          {(items) =>
            items.length ? (
              <ul>
                {items.map((t) => (
                  <Row key={t.id} name={t.name} onEdit={() => setEditing({ terms: t })}>
                    {t.type === 'days' ? (t.due_days ? `Due after ${t.due_days} days` : 'Due at once') : `Due on day ${t.due_days} of the month`}
                    {!isZero(t.discount) && `, ${short(t.discount)}% off when paid ${t.type === 'days' ? `within ${t.discount_days} days` : `by day ${t.discount_days}`}`}
                  </Row>
                ))}
              </ul>
            ) : (
              <p className="px-4 py-3 text-ink-soft">Without terms, an invoice is due on the day it is posted.</p>
            )
          }
        </QueryState>
      </List>
      <List title="Tax" add="Add tax" onAdd={() => setEditing({ tax: null })}>
        <QueryState query={taxes}>
          {(items) =>
            items.length ? (
              <ul>
                {items.map((t) => (
                  <Row key={t.id} name={t.name} onEdit={() => setEditing({ tax: t })}>
                    {t.entries.map((e) => `${short(e.amount)}${e.type === 'percent' ? '%' : ' per line'} to ${e.account_name}`).join(', ')}
                  </Row>
                ))}
              </ul>
            ) : (
              <p className="px-4 py-3 text-ink-soft">Add a tax to charge it on invoices or record it on bills.</p>
            )
          }
        </QueryState>
      </List>
      {editing.terms !== undefined && <TermsDialog terms={editing.terms} onClose={close} />}
      {editing.tax !== undefined && <TaxDialog tax={editing.tax} onClose={close} />}
    </>
  )
}

function List({ title, add, onAdd, children }: { title: string; add: string; onAdd: () => void; children: ReactNode }) {
  return (
    <section aria-label={title}>
      <div className="flex items-end justify-between px-4 pb-2 md:px-0">
        <h2 className="font-semibold">{title}</h2>
        <Button size="sm" onClick={onAdd}>
          <Plus aria-hidden />
          {add}
        </Button>
      </div>
      <Sheet>{children}</Sheet>
    </section>
  )
}

function Row({ name, onEdit, children }: { name: string; onEdit: () => void; children: ReactNode }) {
  return (
    <li className="flex items-center justify-between gap-4 border-b border-rule px-4 py-2 last:border-0 even:bg-band">
      <span className="min-w-0">
        <span className="font-medium">{name}</span>
        <span className="block text-ink-soft">{children}</span>
      </span>
      <Button size="sm" aria-label={`Edit ${name}`} onClick={onEdit}>
        Edit
      </Button>
    </li>
  )
}

function TermsDialog({ terms, onClose }: { terms: Terms | null; onClose: () => void }) {
  const requestId = useRequestId()
  const [name, setName] = useState(terms?.name ?? '')
  const [type, setType] = useState<Terms['type']>(terms?.type ?? 'days')
  const [due, setDue] = useState(`${terms?.due_days ?? 30}`)
  const [discount, setDiscount] = useState(terms && !isZero(terms.discount) ? short(terms.discount) : '')
  const [discountDays, setDiscountDays] = useState(terms?.discount_days ? `${terms.discount_days}` : '')
  const [problem, setProblem] = useState<Record<string, string>>({})
  const refresh = useRefreshWhenOutdated()
  const save = useWrite(
    (body: Record<string, unknown>) =>
      terms
        ? patch<Terms>(`/terms/${terms.id}`, terms.version, body)
        : api<Terms>('POST', '/terms', { body: { ...body, request_id: requestId.idFor(body) } }),
    {
      onSuccess: (saved) => (toast(`${saved.name} ${terms ? 'saved' : 'added'}`), onClose()),
      onError: (error) => {
        refresh(error)
        if (error instanceof ApiError && error.field) setProblem({ [error.field]: error.message })
      },
    },
  )
  const submit = () => {
    const wrong: Record<string, string> = {}
    const off = discount.trim() ? parseInput(discount.replace(/%\s*$/, '')) : '0'
    if (!name.trim()) wrong.name = 'Enter a name.'
    if (whole(due) === null) wrong.due_days = 'Enter a whole number.'
    if (off === null) wrong.discount = 'Enter a percentage.'
    if (discountDays.trim() && whole(discountDays) === null) wrong.discount_days = 'Enter a whole number.'
    setProblem(wrong)
    if (!Object.keys(wrong).length) save.mutate({ name: name.trim(), type, due_days: whole(due), discount: off, discount_days: whole(discountDays) ?? 0 })
  }
  const day = type === 'days'
  const placed = save.error instanceof ApiError && ['name', 'due_days', 'discount', 'discount_days'].includes(save.error.field ?? '')
  return (
    <FormDialog open onClose={onClose} title={terms ? `Edit ${terms.name}` : 'New payment terms'} submitLabel={terms ? 'Save changes' : 'Add terms'} busy={save.isPending} onSubmit={submit} error={placed ? undefined : outdatedMessage(save.error)}>
      <Field label="Name" error={problem.name} hint="Shown on invoices, such as Net 30.">
        <Input autoFocus value={name} onChange={(e) => setName(e.target.value)} />
      </Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Due">
          <Select value={type} onChange={(e) => setType(e.target.value as Terms['type'])}>
            <option value="days">After a number of days</option>
            <option value="day_of_month">On a day of the month</option>
          </Select>
        </Field>
        <Field label={day ? 'Days' : 'Day of the month'} error={problem.due_days}>
          <Input inputMode="numeric" className="figures text-right" value={due} onChange={(e) => setDue(e.target.value)} />
        </Field>
        <Field label="Early discount (%)" error={problem.discount}>
          <Input inputMode="decimal" className="figures text-right" value={discount} onChange={(e) => setDiscount(e.target.value)} />
        </Field>
        <Field label={day ? 'If paid within days' : 'If paid by day'} error={problem.discount_days}>
          <Input inputMode="numeric" className="figures text-right" value={discountDays} onChange={(e) => setDiscountDays(e.target.value)} />
        </Field>
      </div>
      {terms && <p className="text-ink-soft">Invoices and bills that are already posted keep the terms they had.</p>}
    </FormDialog>
  )
}

type Rate = { key: number; account_id: string | null; type: 'percent' | 'amount'; amount: string }
let made = 0
const newRate = (): Rate => ({ key: ++made, account_id: null, type: 'percent', amount: '' })

function TaxDialog({ tax, onClose }: { tax: TaxTable | null; onClose: () => void }) {
  const requestId = useRequestId()
  const [name, setName] = useState(tax?.name ?? '')
  const [rates, setRates] = useState<Rate[]>(() => tax?.entries.map((e) => ({ ...newRate(), account_id: e.account_id, type: e.type, amount: short(e.amount) })) ?? [newRate()])
  const [problem, setProblem] = useState<Record<string, string>>({})
  const refresh = useRefreshWhenOutdated()
  const save = useWrite(
    (body: Record<string, unknown>) =>
      tax
        ? patch<TaxTable>(`/tax_tables/${tax.id}`, tax.version, body)
        : api<TaxTable>('POST', '/tax_tables', { body: { ...body, request_id: requestId.idFor(body) } }),
    {
      onSuccess: (saved) => (toast(`${saved.name} ${tax ? 'saved' : 'added'}`), onClose()),
      onError: (error) => {
        refresh(error)
        if (!(error instanceof ApiError) || !error.field) return
        const at = /^entries\.(\d+)/.exec(error.field)
        setProblem({ [at ? `rate${rates[+at[1]!]?.key}` : error.field]: error.message })
      },
    },
  )
  const set = (key: number, change: Partial<Rate>) => setRates((all) => all.map((r) => (r.key === key ? { ...r, ...change } : r)))
  const submit = () => {
    const wrong: Record<string, string> = {}
    if (!name.trim()) wrong.name = 'Enter a name.'
    const entries = rates.map((r) => {
      const amount = parseInput(r.amount.replace(/%\s*$/, ''))
      if (amount === null || !r.account_id) wrong[`rate${r.key}`] = 'Enter a rate and the account it goes to.'
      return { account_id: r.account_id, type: r.type, amount }
    })
    setProblem(wrong)
    if (!Object.keys(wrong).length) save.mutate({ name: name.trim(), entries })
  }
  const placed = save.error instanceof ApiError && /^(name$|entries\.)/.test(save.error.field ?? '')
  return (
    <FormDialog open wide onClose={onClose} title={tax ? `Edit ${tax.name}` : 'New tax'} submitLabel={tax ? 'Save changes' : 'Add tax'} busy={save.isPending} onSubmit={submit} error={placed ? undefined : outdatedMessage(save.error)}>
      <Field label="Name" error={problem.name} hint="Such as State sales tax.">
        <Input autoFocus value={name} onChange={(e) => setName(e.target.value)} />
      </Field>
      <div role="group" aria-label="Rates" className="space-y-2">
        {rates.map((r, i) => (
          <div key={r.key}>
            <div className="grid grid-cols-[5rem_1fr_auto] items-end gap-2 sm:grid-cols-[6rem_9rem_1fr_auto]">
              <Field label="Rate">
                <Input inputMode="decimal" className="figures text-right" value={r.amount} onChange={(e) => set(r.key, { amount: e.target.value })} />
              </Field>
              <Field label="Kind">
                <Select value={r.type} onChange={(e) => set(r.key, { type: e.target.value as Rate['type'] })}>
                  <option value="percent">Percent</option>
                  <option value="amount">Fixed amount</option>
                </Select>
              </Field>
              <Field label="Goes to account" className="col-span-2 row-start-2 sm:col-span-1 sm:row-start-auto">
                <AccountPicker allow={canPost} value={r.account_id} onChange={(account_id) => set(r.key, { account_id })} />
              </Field>
              {rates.length > 1 && (
                <Button variant="quiet" size="icon" aria-label={`Remove rate ${i + 1}`} onClick={() => setRates((all) => all.filter((x) => x.key !== r.key))}>
                  <X />
                </Button>
              )}
            </div>
            {problem[`rate${r.key}`] && <p className="pt-1 text-sm text-negative">{problem[`rate${r.key}`]}</p>}
          </div>
        ))}
      </div>
      <Button size="sm" onClick={() => setRates((all) => [...all, newRate()])}>
        <Plus aria-hidden />
        Add another rate
      </Button>
      {tax && <p className="text-ink-soft">Invoices and bills that are already posted keep the rates they had.</p>}
    </FormDialog>
  )
}
