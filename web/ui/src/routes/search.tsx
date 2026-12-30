import { createRoute } from '@tanstack/react-router'
import { useState } from 'react'
import { z } from 'zod'

import { rootRoute } from '@/app/root'
import { AccountPicker } from '@/components/account-picker'
import { DateInput } from '@/components/date-input'
import { MoneyInput } from '@/components/money'
import { Page, Sheet, ShowMore } from '@/components/page'
import { Empty, ErrorState, Loading } from '@/components/states'
import { TransactionEditor } from '@/components/transaction-editor'
import { TransactionTable } from '@/components/transaction-table'
import { Button, Field, Input } from '@/components/ui'
import { downloadUrl } from '@/lib/api'
import { isIsoDate } from '@/lib/dates'
import { mayCloseEditor } from '@/lib/hooks'
import { parseInput } from '@/lib/money'
import { useSearch } from '@/lib/queries'
import type { Account, Transaction } from '@/lib/types'

const date = z.string().refine(isIsoDate).optional().catch(undefined)
// "250" in the address arrives as a number. Turn it back into the text it was.
const text = z.union([z.string(), z.number().transform((n) => `${n}`)]).optional().catch(undefined)
const amount = text.transform((t) => (t === undefined ? undefined : (parseInput(t) ?? undefined))).optional()
const filters = z.object({ text, account_id: z.string().optional().catch(undefined), date_from: date, date_to: date, amount_min: amount, amount_max: amount })
type Filters = z.infer<typeof filters>

export const searchRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/search',
  validateSearch: (search): Filters => filters.parse(search),
  component: function SearchPage() {
    const search = searchRoute.useSearch()
    return <Search key={JSON.stringify(search)} search={search} />
  },
})

const anyPostable = (a: Account) => !a.placeholder

function Search({ search }: { search: Filters }) {
  const navigate = searchRoute.useNavigate()
  const [form, setForm] = useState<Filters>(search)
  const [held, setHeld] = useState<{ id: string; rows: Transaction[] } | null>(null)
  const set = (change: Partial<Filters>) => setForm((f) => ({ ...f, ...change }))
  const active = Object.values(search).some(Boolean)
  const results = useSearch(search, '50', active)
  const rows = held?.rows ?? results.items
  const close = () => setHeld(null)

  return (
    <Page
      title="Search"
      actions={
        active && (
          <Button asChild>
            <a download href={downloadUrl('/search.csv', search)}>
              Download CSV
            </a>
          </Button>
        )
      }
    >
      <form
        role="search"
        aria-label="Search the book"
        className="grid grid-cols-2 items-end gap-3 px-4 pb-4 md:grid-cols-4 md:px-0 xl:grid-cols-[minmax(9rem,2fr)_minmax(9rem,2fr)_9.5rem_9.5rem_7rem_7rem_auto]"
        onSubmit={(e) => {
          e.preventDefault()
          const next = filters.parse(Object.fromEntries(Object.entries(form).map(([k, v]) => [k, v?.trim() || undefined])))
          void navigate({ search: next })
        }}
      >
        <Field label="Words" className="col-span-2 md:col-span-1">
          <Input autoFocus={!active} value={form.text ?? ''} onChange={(e) => set({ text: e.target.value })} placeholder="Description, number, notes or memo" />
        </Field>
        <Field label="Account" className="col-span-2 md:col-span-1">
          <AccountPicker placeholder="Any account" allow={anyPostable} value={form.account_id ?? null} onChange={(id) => set({ account_id: id ?? undefined })} />
        </Field>
        <Field label="From date">
          <DateInput value={form.date_from ?? ''} onChange={(date_from) => set({ date_from })} />
        </Field>
        <Field label="To date">
          <DateInput value={form.date_to ?? ''} onChange={(date_to) => set({ date_to })} />
        </Field>
        <Field label="At least">
          <MoneyInput value={form.amount_min ?? ''} onChange={(amount_min) => set({ amount_min })} />
        </Field>
        <Field label="At most">
          <MoneyInput value={form.amount_max ?? ''} onChange={(amount_max) => set({ amount_max })} />
        </Field>
        <Button type="submit" variant="primary" className="h-8 pointer-coarse:h-11">
          Search
        </Button>
      </form>

      {active && (
        <Sheet>
          {results.isPending ? (
            <Loading label="Searching" />
          ) : results.error && !rows.length ? (
            <ErrorState error={results.error} retry={() => void results.refetch()} />
          ) : rows.length === 0 ? (
            <Empty title="Nothing matches">Try fewer words, or clear the account and dates.</Empty>
          ) : (
            <>
              <TransactionTable
                label="Search results, newest first"
                rows={rows}
                onOpen={(t) => held?.id !== t.id && (!held || mayCloseEditor()) && setHeld({ id: t.id, rows })}
                expanded={(t) => (held?.id === t.id ? <TransactionEditor transaction={t} onSaved={close} onDeleted={close} onCancel={close} /> : null)}
              />
              {!held && <ShowMore query={results} />}
            </>
          )}
        </Sheet>
      )}
    </Page>
  )
}
