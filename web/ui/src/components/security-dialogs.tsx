import { useState } from 'react'

import { unitName } from '@/lib/accounts'
import { api, useRequestId } from '@/lib/api'
import { today } from '@/lib/dates'
import { placeError } from '@/lib/form-errors'
import { useCurrencies, useSecurities } from '@/lib/investment-queries'
import { canHoldShares, type Price, type Security } from '@/lib/investments'
import { patch } from '@/lib/landed'
import { parseInput, sign } from '@/lib/money'
import { useMe, useWrite } from '@/lib/queries'
import type { Account } from '@/lib/types'
import { outdatedMessage, useRefreshWhenOutdated } from '@/lib/use-refresh'
import { AccountPicker } from './account-picker'
import { DateInput } from './date-input'
import { FormDialog } from './dialog'
import { toast } from './toast'
import { Field, Input, Select } from './ui'

type SecurityForm = { symbol: string; exchange: string; name: string; code: string }
const NEW: SecurityForm = { symbol: '', exchange: '', name: '', code: '' }

function SecurityFields({ form, set, at }: { form: SecurityForm; set: (change: Partial<SecurityForm>) => void; at: (field: string) => string | undefined }) {
  return (
    <>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Symbol" error={at('symbol')} hint="Such as ACME.">
          <Input value={form.symbol} onChange={(e) => set({ symbol: e.target.value })} />
        </Field>
        <Field label="Exchange" error={at('exchange')} hint="Such as NYSE. Optional.">
          <Input value={form.exchange} onChange={(e) => set({ exchange: e.target.value })} />
        </Field>
      </div>
      <Field label="Full name" error={at('name')}>
        <Input value={form.name} onChange={(e) => set({ name: e.target.value })} />
      </Field>
    </>
  )
}

const checkSecurity = (form: SecurityForm) => ({
  symbol: form.symbol.trim() ? undefined : 'Enter a symbol.',
  name: form.name.trim() ? undefined : 'Enter a name.',
})
const bodyOf = (form: SecurityForm) => ({
  symbol: form.symbol.trim(), ...(form.exchange.trim() ? { exchange: form.exchange.trim() } : {}), name: form.name.trim(), code: form.code.trim(),
})

export function SecurityDialog({ security, onClose }: { security?: Security; onClose: () => void }) {
  const requestId = useRequestId()
  const refresh = useRefreshWhenOutdated()
  const [form, setForm] = useState<SecurityForm>(security ?? NEW)
  const [checked, setChecked] = useState(false)
  const problems: Record<string, string | undefined> = checkSecurity(form)
  const save = useWrite(
    () => {
      const body = bodyOf(form)
      return security
        ? patch<Security>(`/securities/${encodeURIComponent(security.id)}`, security.version, { name: body.name, code: body.code })
        : api<Security>('POST', '/securities', { body: { ...body, request_id: requestId.idFor(body) } })
    },
    { onSuccess: (s) => (requestId.done(), toast(`${s.symbol} ${security ? 'saved' : 'added'}`), onClose()), onError: refresh },
  )
  const error = placeError(save.error, ['symbol', 'exchange', 'name', 'code'])
  const at = (field: string) => (checked ? problems[field] : undefined) ?? error.at(field)
  const set = (change: Partial<SecurityForm>) => setForm((f) => ({ ...f, ...change }))
  return (
    <FormDialog
      open
      onClose={onClose}
      title={security ? `Edit ${security.symbol}` : 'New stock or fund'}
      description={security ? undefined : 'This adds it to the list of prices. To own shares of it, add an account under Investments.'}
      submitLabel={security ? 'Save changes' : 'Add stock or fund'}
      busy={save.isPending}
      error={error.rest && outdatedMessage(save.error)}
      onSubmit={() => (setChecked(true), Object.values(problems).every((p) => !p) && save.mutate(undefined))}
    >
      {security ? (
        <Field label="Full name" error={at('name')}>
          <Input autoFocus value={form.name} onChange={(e) => set({ name: e.target.value })} />
        </Field>
      ) : (
        <SecurityFields form={form} set={set} at={at} />
      )}
      <Field label="Other code" hint="Such as an ISIN or CUSIP. Optional." error={at('code')}>
        <Input value={form.code} onChange={(e) => set({ code: e.target.value })} />
      </Field>
    </FormDialog>
  )
}

/** One price for a stock, or an exchange rate for a currency. */
export function PriceDialog({ commodity, onClose }: { commodity?: string; onClose: () => void }) {
  const requestId = useRequestId()
  const book = useMe().data?.currency ?? ''
  const securities = useSecurities().data?.items ?? []
  const currencies = useCurrencies().data?.items ?? []
  const [form, setForm] = useState({ commodity: commodity ?? '', currency: '', date: today(), price: '' })
  const [checked, setChecked] = useState(false)
  const set = (change: Partial<typeof form>) => setForm((f) => ({ ...f, ...change }))
  const currency = form.currency || securities.find((s) => s.id === form.commodity)?.latest_price?.currency || book
  const price = parseInput(form.price)
  const problems: Record<string, string | undefined> = {
    commodity: form.commodity ? undefined : 'Choose what this is the price of.',
    date: form.date ? undefined : 'Enter a date.',
    price: price !== null && sign(price) > 0 ? undefined : 'Enter a price above zero.',
  }
  const save = useWrite(
    () => {
      const body = { commodity: form.commodity, currency, date: form.date, price: price! }
      return api<Price>('POST', '/prices', { body: { ...body, request_id: requestId.idFor(body) } })
    },
    { onSuccess: () => (requestId.done(), toast('Price saved'), onClose()) },
  )
  const error = placeError(save.error, ['commodity', 'currency', 'date', 'price'])
  const at = (field: string) => (checked ? problems[field] : undefined) ?? error.at(field)
  return (
    <FormDialog
      open
      onClose={onClose}
      title="Add a price"
      submitLabel="Save price"
      busy={save.isPending}
      error={error.rest}
      onSubmit={() => (setChecked(true), Object.values(problems).every((p) => !p) && save.mutate(undefined))}
    >
      <Field label="Price of one" error={at('commodity')}>
        <Select value={form.commodity} onChange={(e) => set({ commodity: e.target.value, currency: '' })}>
          <option value="">Choose</option>
          {securities.length > 0 && (
            <optgroup label="Stocks and funds">
              {securities.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.symbol}, {s.name}
                </option>
              ))}
            </optgroup>
          )}
          <optgroup label="Currencies">
            {currencies.map((c) => (
              <option key={c.code} value={c.code}>
                {c.code}, {c.name}
              </option>
            ))}
          </optgroup>
        </Select>
      </Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Price" error={at('price')}>
          <Input inputMode="decimal" className="figures text-right" autoFocus={Boolean(commodity)} value={form.price} onChange={(e) => set({ price: e.target.value })} />
        </Field>
        <Field label="In" error={at('currency')}>
          <Select value={currency} onChange={(e) => set({ currency: e.target.value })}>
            {currencies.map((c) => (
              <option key={c.code} value={c.code}>
                {c.code}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      <Field label="Date" error={at('date')} hint="A price already saved for this day is replaced.">
        <DateInput value={form.date} onChange={(date) => set({ date })} />
      </Field>
    </FormDialog>
  )
}

const ADD = 'new'

/** An account that holds shares, together with the security itself if that is new too. */
export function StockAccountDialog({ onClose }: { onClose: () => void }) {
  const securityId = useRequestId()
  const accountId = useRequestId()
  const securities = useSecurities().data?.items ?? []
  const [choice, setChoice] = useState('')
  const [form, setForm] = useState(NEW)
  const [type, setType] = useState('STOCK')
  const [parent, setParent] = useState<string | null>(null)
  const [checked, setChecked] = useState(false)
  const chosen = choice || (securities.length ? '' : ADD)
  const problems: Record<string, string | undefined> = {
    ...(chosen === ADD ? checkSecurity(form) : {}),
    currency: chosen ? undefined : 'Choose one.',
    parent_id: parent ? undefined : 'Choose an asset account to put it in.',
  }
  const save = useWrite(
    async () => {
      // If only the account fails, sending this again gets the same security back.
      const fields = bodyOf(form)
      const security = chosen === ADD
        ? await api<Security>('POST', '/securities', { body: { ...fields, request_id: securityId.idFor(fields) } })
        : securities.find((s) => s.id === chosen)!
      const body = { name: security.symbol, description: security.name, type, currency: security.id, parent_id: parent }
      return api<Account>('POST', '/accounts', { body: { ...body, request_id: accountId.idFor(body) } })
    },
    { onSuccess: (a) => (securityId.done(), accountId.done(), toast(`${a.name} added`), onClose()) },
  )
  const error = placeError(save.error, ['symbol', 'exchange', 'name', 'currency', 'type', 'parent_id'])
  const at = (field: string) => (checked ? problems[field] : undefined) ?? error.at(field)
  return (
    <FormDialog
      open
      onClose={onClose}
      title="New investment account"
      description="Each stock or fund you own has its own account, which counts the shares."
      submitLabel="Add account"
      busy={save.isPending}
      error={error.rest}
      onSubmit={() => (setChecked(true), Object.values(problems).every((p) => !p) && save.mutate(undefined))}
    >
      <Field label="Stock or fund" error={at('currency')}>
        <Select value={chosen} onChange={(e) => setChoice(e.target.value)}>
          <option value="">Choose</option>
          <option value={ADD}>A new one</option>
          {securities.map((s) => (
            <option key={s.id} value={s.id}>
              {unitName(s.id)}, {s.name}
            </option>
          ))}
        </Select>
      </Field>
      {chosen === ADD && <SecurityFields form={form} set={(change) => setForm((f) => ({ ...f, ...change }))} at={at} />}
      <Field label="Kind" error={at('type')}>
        <Select value={type} onChange={(e) => setType(e.target.value)}>
          <option value="STOCK">Stock</option>
          <option value="MUTUAL">Mutual fund</option>
        </Select>
      </Field>
      <Field label="Put it inside" error={at('parent_id')} hint="Usually your brokerage or investments account.">
        <AccountPicker allow={canHoldShares} value={parent} onChange={setParent} />
      </Field>
    </FormDialog>
  )
}

