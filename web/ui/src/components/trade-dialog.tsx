import { useCallback, useState, type ComponentProps } from 'react'

import { isSecurityType, unitName } from '@/lib/accounts'
import { api, useRequestId } from '@/lib/api'
import { today } from '@/lib/dates'
import { placeError } from '@/lib/form-errors'
import { canPayFrom, canTakeGain, isExpense, isIncome, readTrade, type Trade, type TradeForm, type TradeKind } from '@/lib/investments'
import { format, sign } from '@/lib/money'
import { useAccounts, useMe, useWrite } from '@/lib/queries'
import type { Account } from '@/lib/types'
import { AccountPicker } from './account-picker'
import { DateInput } from './date-input'
import { FormDialog } from './dialog'
import { MoneyInput } from './money'
import { toast } from './toast'
import { Field, Input, Select } from './ui'

const TITLES: Record<TradeKind, [title: string, submit: string, done: string]> = {
  buy: ['Buy shares', 'Record purchase', 'Purchase recorded'],
  sell: ['Sell shares', 'Record sale', 'Sale recorded'],
  dividend: ['Record a dividend', 'Record dividend', 'Dividend recorded'],
  split: ['Record a stock split', 'Record stock split', 'Stock split recorded'],
}

const NOTES: Partial<Record<TradeKind, string>> = {
  buy: 'Enter purchases in date order. If you buy the same stock more than once on one day, a later sale uses the last purchase of that day first.',
  sell: 'The oldest shares are sold first. Of several purchases on one day, the last one goes first. The gain is worked out from what those shares cost. Capital that was returned to you is not counted, so after that the gain shown is too low.',
  split: 'For a 2 for 1 split, enter 2 new shares for every 1 old share. What you paid stays the same.',
}

const holdsShares = (a: Account) => isSecurityType(a.type) && !a.placeholder && !a.hidden

/** Buy, sell, dividend or split. Mount it only while it is open. */
export function TradeDialog({ kind, accountId, onClose }: { kind: TradeKind; accountId?: string; onClose: () => void }) {
  const { byId } = useAccounts()
  const book = useMe().data?.currency ?? 'USD'
  const requestId = useRequestId()
  const [checked, setChecked] = useState(false)
  const [form, setForm] = useState<TradeForm>({
    account_id: accountId ?? null, date: today(), shares: '', priceBy: 'price', price: '', amount: '', cash_account_id: null, fee: '',
    fee_account_id: null, gain_account_id: null, income_account_id: null, new_shares: '2', old_shares: '1', description: '',
  })
  const set = (change: Partial<TradeForm>) => setForm((f) => ({ ...f, ...change }))
  const currency = (form.cash_account_id && byId.get(form.cash_account_id)?.currency) || book
  const { body, problems } = readTrade(kind, form, currency)

  const save = useWrite(() => api<Trade>('POST', `/investments/${kind}`, { body: { ...body, request_id: requestId.idFor(body) } }), {
    onSuccess: (trade) => {
      requestId.done()
      const gain = trade.realised_gain
      toast(kind === 'sell' && gain ? `Sale recorded, with a ${sign(gain) < 0 ? 'loss' : 'gain'} of ${format(gain.replace('-', ''), trade.currency)}` : TITLES[kind][2])
      onClose()
    },
  })
  const error = placeError(save.error, Object.keys(form))
  const at = (field: keyof TradeForm) => (checked ? problems[field] : undefined) ?? error.at(field)
  const [title, submit] = TITLES[kind]
  const symbol = form.account_id && unitName(byId.get(form.account_id)?.currency ?? '')
  const trading = kind === 'buy' || kind === 'sell'

  return (
    <FormDialog
      open
      onClose={onClose}
      title={title}
      description={NOTES[kind]}
      submitLabel={submit}
      busy={save.isPending}
      error={error.rest}
      onSubmit={() => (setChecked(true), body && save.mutate(undefined))}
    >
      <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_9rem]">
        <Field label="Investment account" error={at('account_id')}>
          <AccountPicker allow={holdsShares} value={form.account_id} onChange={(account_id) => set({ account_id })} />
        </Field>
        <Field label="Date" error={at('date')}>
          <DateInput value={form.date} onChange={(date) => set({ date })} />
        </Field>
      </div>

      {trading && (
        <>
          <Field label={symbol ? `Shares of ${symbol}` : 'Shares'} error={at('shares')}>
            <Input inputMode="decimal" className="figures text-right" value={form.shares} onChange={(e) => set({ shares: e.target.value })} />
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Enter">
              <Select value={form.priceBy} onChange={(e) => set({ priceBy: e.target.value as TradeForm['priceBy'] })}>
                <option value="price">Price per share</option>
                <option value="amount">Total before fees</option>
              </Select>
            </Field>
            {form.priceBy === 'price' ? (
              <Field label={`Price per share, ${currency}`} error={at('price')}>
                <Input inputMode="decimal" className="figures text-right" value={form.price} onChange={(e) => set({ price: e.target.value })} />
              </Field>
            ) : (
              <Field label={`Total before fees, ${currency}`} error={at('amount')}>
                <MoneyInput currency={currency} value={form.amount} onChange={(amount) => set({ amount })} />
              </Field>
            )}
          </div>
        </>
      )}
      {kind === 'dividend' && (
        <Field label={`Amount received, ${currency}`} error={at('amount')}>
          <MoneyInput currency={currency} value={form.amount} onChange={(amount) => set({ amount })} />
        </Field>
      )}
      {kind === 'split' && (
        <div className="grid grid-cols-2 gap-3">
          <Field label="New shares" error={at('new_shares')}>
            <Input inputMode="numeric" className="figures" value={form.new_shares} onChange={(e) => set({ new_shares: e.target.value })} />
          </Field>
          <Field label="For every old shares" error={at('old_shares')}>
            <Input inputMode="numeric" className="figures" value={form.old_shares} onChange={(e) => set({ old_shares: e.target.value })} />
          </Field>
        </div>
      )}
      {kind !== 'split' && (
        <Field label={kind === 'buy' ? 'Paid from' : 'Paid into'} error={at('cash_account_id')}>
          <AccountPicker allow={canPayFrom} value={form.cash_account_id} onChange={(cash_account_id) => set({ cash_account_id })} />
        </Field>
      )}
      {kind === 'sell' && (
        <Field label="Gain or loss goes to" error={at('gain_account_id')} hint="Usually an income account for capital gains.">
          <PickIn currency={currency} allow={canTakeGain} value={form.gain_account_id} onChange={(gain_account_id) => set({ gain_account_id })} />
        </Field>
      )}
      {kind === 'dividend' && (
        <Field label="Income account" error={at('income_account_id')}>
          <PickIn currency={currency} allow={isIncome} value={form.income_account_id} onChange={(income_account_id) => set({ income_account_id })} />
        </Field>
      )}
      {trading && (
        <div className="grid grid-cols-[8rem_minmax(0,1fr)] gap-3">
          <Field label="Fee" error={at('fee')}>
            <MoneyInput currency={currency} value={form.fee} onChange={(fee) => set({ fee })} />
          </Field>
          <Field
            label="Fee account"
            error={at('fee_account_id')}
            hint={kind === 'buy' ? 'Leave empty to add the fee to the cost of the shares.' : 'Leave empty to take the fee off the sale.'}
          >
            <PickIn currency={currency} allow={isExpense} value={form.fee_account_id} onChange={(fee_account_id) => set({ fee_account_id })} />
          </Field>
        </div>
      )}
      <Field label="Description" hint="Optional.">
        <Input value={form.description} onChange={(e) => set({ description: e.target.value })} />
      </Field>
    </FormDialog>
  )
}

type PickProps = Omit<ComponentProps<typeof AccountPicker>, 'allow' | 'ref'> & { currency: string; allow: (a: Account) => boolean }

/** Only accounts in the currency of the trade. */
function PickIn({ allow, currency, ...rest }: PickProps) {
  const fits = useCallback((a: Account) => allow(a) && a.currency === currency, [allow, currency])
  return <AccountPicker allow={fits} {...rest} />
}
