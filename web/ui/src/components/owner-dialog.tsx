import { useEffect, useState } from 'react'

import { api, ApiError, isStale, messageOf, useRequestId } from '@/lib/api'
import { fetchOwner, useTaxTables, type Side } from '@/lib/business'
import { patch } from '@/lib/landed'
import type { Address, Owner } from '@/lib/business-types'
import { mayCloseEditor, useUnsavedWarning } from '@/lib/hooks'
import { useCurrencies, useMe, useWrite } from '@/lib/queries'
import { isZero, parseInput } from '@/lib/money'
import { TermsSelect } from './business-links'
import { FormDialog } from './dialog'
import { MoneyInput } from './money'
import { StaleNotice } from './stale'
import { toast } from './toast'
import { Checkbox, Field, Input, Select, Textarea } from './ui'

const NO_ADDRESS: Address = { name: '', line1: '', line2: '', line3: '', line4: '', phone: '', fax: '', email: '' }

type Form = {
  name: string
  number: string
  currency: string
  address: Address
  shipping_address: Address
  terms_id: string
  tax_table_id: string
  tax_included: string
  discount: string
  credit_limit: string
  notes: string
  active: boolean
}

const formOf = (o: Owner | undefined): Form => ({
  name: o?.name ?? '',
  number: o?.number ?? '',
  currency: o?.currency ?? '',
  address: o?.address ?? NO_ADDRESS,
  shipping_address: o?.shipping_address ?? NO_ADDRESS,
  terms_id: o?.terms_id ?? '',
  tax_table_id: o?.tax_table_id ?? '',
  tax_included: o?.tax_included ? 'yes' : 'no',
  discount: o?.discount && !isZero(o.discount) ? o.discount : '',
  credit_limit: o?.credit_limit && !isZero(o.credit_limit) ? o.credit_limit : '',
  notes: o?.notes ?? '',
  active: o?.active ?? true,
})

const LINES = ['line1', 'line2', 'line3', 'line4'] as const
const linesOf = (a: Address) => LINES.map((k) => a[k]).join('\n').trimEnd()

/** The engine keeps four lines. Anything past the third stays together on the fourth. */
function withLines(a: Address, text: string): Address {
  const rows = text.split('\n')
  return { ...a, line1: rows[0] ?? '', line2: rows[1] ?? '', line3: rows[2] ?? '', line4: rows.slice(3).join(', ') }
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

/** Create or edit a customer or vendor. Mount it only while it is open. */
export function OwnerDialog({ side, owner, onClose, onSaved }: { side: Side; owner?: Owner; onClose: () => void; onSaved?: (saved: Owner) => void }) {
  const [base, setBase] = useState(owner)
  const [form, setForm] = useState(() => formOf(owner))
  const [text, setText] = useState(() => ({ address: linesOf(formOf(owner).address), shipping: linesOf(formOf(owner).shipping_address) }))
  const [problem, setProblem] = useState<{ field: string; message: string } | null>(null)
  const [stale, setStale] = useState(false)
  const requestId = useRequestId()
  const [opened] = useState({ form, text })
  const [done, setDone] = useState<Owner | null>(null)
  useUnsavedWarning(!done && !same({ form, text }, opened))
  // After the leave-page guard has let go.
  useEffect(() => {
    if (!done) return
    onSaved?.(done)
    onClose()
    // eslint-disable-next-line react-hooks/exhaustive-deps -- runs once, when it is saved
  }, [done])
  const taxes = useTaxTables().data ?? []
  const currencies = useCurrencies().data ?? []
  const main = useMe().data?.currency
  const number = (text: string, key: 'discount' | 'credit_limit') =>
    key === 'discount' ? parseInput(text.replace(/%\s*$/, '')) : parseInput(text, form.currency || main || undefined)
  const set = (change: Partial<Form>) => setForm((f) => ({ ...f, ...change }))
  const customer = side.name === 'customer'

  const save = useWrite(
    async () => {
      const now: Form = {
        ...form,
        name: form.name.trim(),
        address: withLines(form.address, text.address),
        shipping_address: withLines(form.shipping_address, text.shipping),
      }
      const before = formOf(base)
      const send: Record<string, unknown> = {}
      for (const key of Object.keys(now) as (keyof Form)[]) {
        if (same(now[key], before[key])) continue
        if (!customer && (key === 'shipping_address' || key === 'discount' || key === 'credit_limit')) continue
        if (key === 'address' || key === 'shipping_address') {
          send[key] = Object.fromEntries(Object.entries(now[key]).filter(([k, v]) => v !== before[key][k as keyof Address]))
        } else if (key === 'terms_id' || key === 'tax_table_id') send[key] = now[key] || null
        else if (key === 'tax_included') send[key] = now[key] === 'yes'
        else if (key === 'discount' || key === 'credit_limit') send[key] = now[key].trim() ? number(now[key], key) : '0'
        else send[key] = now[key]
      }
      if (base) {
        // Nothing to send: do not write an empty change to the log.
        if (!Object.keys(send).length) return base
        return patch<Owner>(`/${side.owners}/${base.id}`, base.version, send)
      }
      return api<Owner>('POST', `/${side.owners}`, { body: { ...send, request_id: requestId.idFor(send) } })
    },
    {
      onSuccess: (saved) => {
        requestId.done()
        toast(base ? `${saved.name} saved` : `${saved.name} added`)
        setDone(saved)
      },
      onError: (error) => {
        if (isStale(error)) setStale(true)
        else if (error instanceof ApiError && error.field) setProblem({ field: error.field, message: error.message })
      },
    },
  )

  const readable = (key: 'discount' | 'credit_limit') => form[key].trim() === '' || number(form[key], key) !== null

  const submit = () => {
    if (stale) return
    const wrong = !form.name.trim()
      ? { field: 'name', message: 'Enter a name.' }
      : !readable('discount')
        ? { field: 'discount', message: 'Enter a percentage from 0 to 100.' }
        : !readable('credit_limit')
          ? { field: 'credit_limit', message: 'Enter an amount.' }
          : null
    setProblem(wrong)
    if (!wrong) save.mutate(undefined)
  }

  const at = (field: string) => (problem?.field === field ? problem.message : undefined)
  const placed = problem && ['name', 'number', 'currency', 'discount', 'credit_limit', 'terms_id', 'tax_table_id', 'address.email', 'address.phone'].includes(problem.field)
  const address = (key: keyof Address, label: string, type = 'text') => (
    <Field label={label} error={at(`address.${key}`)}>
      <Input type={type} value={form.address[key]} onChange={(e) => set({ address: { ...form.address, [key]: e.target.value } })} />
    </Field>
  )

  return (
    <FormDialog
      open
      wide
      onClose={() => mayCloseEditor() && onClose()}
      title={base ? `Edit ${base.name}` : `New ${side.name}`}
      submitLabel={base ? 'Save changes' : `Add ${side.name}`}
      busy={save.isPending}
      onSubmit={submit}
      error={
        stale && base ? (
          <StaleNotice
            load={() => fetchOwner(side, base.id)}
            show={(o) => (
              <p className="whitespace-pre-line">
                {[o.name, linesOf(o.address), o.address.phone, o.address.email, o.notes].filter(Boolean).join('\n')}
              </p>
            )}
            onUseTheirs={(o) => {
              setBase(o)
              setForm(formOf(o))
              setText({ address: linesOf(o.address), shipping: linesOf(o.shipping_address ?? NO_ADDRESS) })
              setStale(false)
            }}
            onKeepMine={(o) => {
              // Fields not changed here take their value.
              const [mine, old, theirs] = [form, formOf(base), formOf(o)]
              const keep = Object.fromEntries((Object.keys(mine) as (keyof Form)[]).filter((k) => !same(mine[k], old[k])).map((k) => [k, mine[k]]))
              setForm({ ...theirs, ...keep })
              setText((t) => ({
                address: t.address === linesOf(old.address) ? linesOf(theirs.address) : t.address,
                shipping: t.shipping === linesOf(old.shipping_address) ? linesOf(theirs.shipping_address) : t.shipping,
              }))
              setBase(o)
              setStale(false)
            }}
          />
        ) : save.error && !isStale(save.error) && !placed ? (
          messageOf(save.error)
        ) : undefined
      }
    >
      <div className="grid gap-x-4 gap-y-3 sm:grid-cols-2">
        <Field label="Name" error={at('name')}>
          <Input autoFocus value={form.name} onChange={(e) => set({ name: e.target.value })} />
        </Field>
        <Field label="Number" error={at('number')} hint={base ? undefined : 'Leave empty for the next one.'}>
          <Input value={form.number} onChange={(e) => set({ number: e.target.value })} />
        </Field>
        {address('name', 'Contact person')}
        {address('email', 'Email', 'email')}
        {address('phone', 'Phone', 'tel')}
        {address('fax', 'Fax', 'tel')}
        <Field label={customer ? 'Billing address' : 'Address'}>
          <Textarea rows={4} value={text.address} onChange={(e) => setText((t) => ({ ...t, address: e.target.value }))} />
        </Field>
        {customer && (
          <Field label="Shipping address" hint="Only if it is different.">
            <Textarea rows={4} value={text.shipping} onChange={(e) => setText((t) => ({ ...t, shipping: e.target.value }))} />
          </Field>
        )}
        <Field label="Payment terms" error={at('terms_id')} className={customer ? undefined : 'sm:col-start-1'}>
          <TermsSelect value={form.terms_id} onChange={(terms_id) => set({ terms_id })} />
        </Field>
        <Field label="Tax" error={at('tax_table_id')}>
          <Select value={form.tax_table_id} onChange={(e) => set({ tax_table_id: e.target.value })}>
            <option value="">The book’s usual tax</option>
            {taxes.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </Select>
        </Field>
        {customer && (
          <>
            <Field label="Usual discount (%)" error={at('discount')}>
              <Input inputMode="decimal" className="figures text-right" value={form.discount} onChange={(e) => set({ discount: e.target.value })} />
            </Field>
            <Field label="Credit limit" error={at('credit_limit')} hint="A note to yourself. Nothing is blocked.">
              <MoneyInput currency={form.currency || main || undefined} value={form.credit_limit} onChange={(credit_limit) => set({ credit_limit })} />
            </Field>
          </>
        )}
        <Field label="Currency" error={at('currency')}>
          <Select value={form.currency} onChange={(e) => set({ currency: e.target.value })}>
            {!base && <option value="">{main ? `${main}, the main currency` : 'The main currency'}</option>}
            {base && !currencies.length && <option>{base.currency}</option>}
            {currencies.map((c) => (
              <option key={c.code} value={c.code}>
                {c.code} {c.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Notes" className="sm:col-span-2">
          <Textarea value={form.notes} onChange={(e) => set({ notes: e.target.value })} />
        </Field>
      </div>
      <Checkbox label="Prices already include tax" checked={form.tax_included === 'yes'} onChange={(e) => set({ tax_included: e.target.checked ? 'yes' : 'no' })} />
      {base && <Checkbox label="Active" hint="Clear this to keep the history but leave them out of lists." checked={form.active} onChange={(e) => set({ active: e.target.checked })} />}
    </FormDialog>
  )
}
