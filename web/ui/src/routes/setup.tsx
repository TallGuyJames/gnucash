import { useQueryClient } from '@tanstack/react-query'
import { createRoute, Link, useNavigate } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { z } from 'zod'

import { rootRoute } from '@/app/root'
import { CompanyForm } from '@/components/company-form'
import { DateInput } from '@/components/date-input'
import { Money, MoneyInput } from '@/components/money'
import { Page, Sheet } from '@/components/page'
import { Empty, Notice, QueryState } from '@/components/states'
import { toast } from '@/components/toast'
import { Button, Checkbox, Field, Select } from '@/components/ui'
import { forDisplay, isBusinessType, isCreditType, isSecurityType, typeInfo, unitName } from '@/lib/accounts'
import { api, ApiError, messageOf, useRequestId } from '@/lib/api'
import { cn } from '@/lib/cn'
import { dateProblem, today } from '@/lib/dates'
import { useUnsavedWarning } from '@/lib/hooks'
import { currencyPlaces, isZero, negate, parseInput, withPlaces, type Decimal } from '@/lib/money'
import { fiscalYearStart } from '@/lib/periods'
import { useAccounts, useCharts, useCurrencies, useMe, useSettings, useWrite } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import type { Account, Chart } from '@/lib/types'
import { AdminsOnly } from './users'

const STEPS = [
  { id: 'accounts', label: 'Accounts' },
  { id: 'company', label: 'Company' },
  { id: 'balances', label: 'Opening balances' },
] as const
type Step = (typeof STEPS)[number]['id']

export const setupRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/setup',
  validateSearch: (s): { step?: Step } => z.object({ step: z.enum(['accounts', 'company', 'balances']).optional().catch(undefined) }).parse(s),
  component: function SetupPage() {
    return useCan('admin') ? <Setup /> : <AdminsOnly title="Set up this book" />
  },
})

function Setup() {
  const step = setupRoute.useSearch().step ?? 'accounts'
  const navigate = useNavigate()
  const settings = useSettings()
  const go = (next: Step) => void navigate({ to: '/setup', search: { step: next } })
  const at = STEPS.findIndex((s) => s.id === step)

  return (
    <Page title="Set up this book">
      <ol aria-label="Steps" className="flex flex-wrap gap-x-6 gap-y-1 px-4 pb-4 md:px-0">
        {STEPS.map((s, i) => (
          <li key={s.id} aria-current={s.id === step ? 'step' : undefined} className={cn(s.id === step ? 'font-semibold' : 'text-ink-soft')}>
            <Link to="/setup" search={{ step: s.id }} className="underline-offset-2 hover:underline pointer-coarse:py-2">
              {i + 1}. {s.label}
            </Link>
            {i < at && <span className="sr-only"> (passed)</span>}
          </li>
        ))}
      </ol>
      {step === 'accounts' && <ChooseChart onNext={() => go('company')} />}
      {step === 'company' && (
        <Sheet>
          <QueryState query={settings}>
            {(data) => <CompanyForm settings={data} submitLabel="Save and continue" onSaved={() => go('balances')} onSkip={() => go('balances')} />}
          </QueryState>
        </Sheet>
      )}
      {step === 'balances' && (
        <QueryState query={settings}>{(data) => <OpeningBalances fiscalStart={data.fiscal_year_start} onDone={() => void navigate({ to: '/accounts' })} />}</QueryState>
      )}
    </Page>
  )
}

function ChooseChart({ onNext }: { onNext: () => void }) {
  const accounts = useAccounts()
  const charts = useCharts()
  const currencies = useCurrencies()
  const main = useMe().data?.currency ?? undefined
  const requestId = useRequestId()
  const client = useQueryClient()
  const [picked, setPicked] = useState<string | null>(null)
  const [currency, setCurrency] = useState<string | null>(null)

  const apply = useWrite(
    async (body: { chart: string; currency?: string }) => {
      try {
        await api('POST', '/setup/chart', { body: { ...body, request_id: requestId.idFor(body) } })
      } catch (error) {
        // The answer was lost, not necessarily the work. Look before asking anybody to try again.
        if (!(error instanceof ApiError && error.unconfirmed)) throw error
        const now = await accounts.refetch()
        if (now.isError || !now.data?.length) throw error
      }
    },
    {
      onSuccess: () => {
        requestId.done()
        // The book takes its main currency from its accounts.
        void client.invalidateQueries({ queryKey: ['me'] })
        toast('Accounts added')
        onNext()
      },
    },
  )

  if (accounts.isSuccess && accounts.list.length > 0 && !apply.isPending) {
    return (
      <Sheet>
        <Empty title="This book already has accounts" action={<Button variant="primary" onClick={onNext}>Continue</Button>}>
          A starter chart can only be added to an empty book.
        </Empty>
      </Sheet>
    )
  }

  return (
    <QueryState query={charts}>
      {(list) => {
        const chart = list.find((c) => c.id === picked) ?? list.find((c) => c.id === 'business') ?? list[0]
        if (!chart) return <Notice>The server has no starter charts. Add accounts yourself on the Accounts screen.</Notice>
        return (
          <form
            aria-label="Starter accounts"
            className="grid items-start gap-6 lg:grid-cols-2"
            onSubmit={(e) => {
              e.preventDefault()
              const code = currency ?? main
              apply.mutate({ chart: chart.id, ...(code ? { currency: code } : {}) })
            }}
          >
            <div className="space-y-4">
              <fieldset>
                <legend className="px-4 pb-2 font-semibold md:px-0">Start from a ready-made list of accounts</legend>
                <Sheet>
                  {list.map((c) => (
                    <label key={c.id} className={cn('flex cursor-pointer gap-3 border-b border-rule px-4 py-2.5 last:border-0', c === chart && 'bg-band')}>
                      <input type="radio" name="chart" className="mt-0.5 size-4 accent-[var(--accent)]" checked={c === chart} onChange={() => setPicked(c.id)} />
                      <span>
                        <span className="font-medium">{c.title}</span>
                        <span className="block text-ink-soft">{c.short_description}</span>
                      </span>
                    </label>
                  ))}
                </Sheet>
              </fieldset>
              <Field label="Main currency" className="max-w-sm px-4 md:px-0" hint="Every account in the list will use it. It is hard to change later.">
                <Select value={currency ?? main ?? ''} onChange={(e) => setCurrency(e.target.value)}>
                  {!currencies.data && <option value={main ?? ''}>{main ?? 'Loading'}</option>}
                  {currencies.data?.map((c) => (
                    <option key={c.code} value={c.code}>
                      {c.code} {c.name}
                    </option>
                  ))}
                </Select>
              </Field>
              {apply.error && (
                <Notice tone="danger">
                  {messageOf(apply.error)}
                  {apply.error instanceof ApiError && apply.error.unconfirmed && ' No accounts were found after that, so it is safe to try again.'}
                </Notice>
              )}
              <div className="flex gap-2 px-4 md:px-0">
                <Button type="submit" variant="primary" busy={apply.isPending}>
                  Add these accounts
                </Button>
                <Button onClick={onNext}>Start without a list</Button>
              </div>
            </div>
            <ChartPreview chart={chart} />
          </form>
        )
      }}
    </QueryState>
  )
}

const INDENT = ['pl-4', 'pl-9', 'pl-14', 'pl-[4.75rem]', 'pl-24']

function ChartPreview({ chart }: { chart: Chart }) {
  return (
    <section aria-label={`Accounts in ${chart.title}`}>
      <h2 className="px-4 pb-2 font-semibold md:px-0">
        {chart.title}: {chart.accounts.length} accounts
      </h2>
      <Sheet className="ledger max-h-[60vh] overflow-y-auto">
        <ul>
          {chart.accounts.map((a) => {
            const path = a.full_name.split(':')
            return (
              <li key={a.full_name} className={cn('flex justify-between gap-4 py-1 pr-4 even:bg-band', INDENT[Math.min(path.length, INDENT.length) - 1])}>
                <span className={cn(path.length === 1 && 'font-semibold')}>{path[path.length - 1]}</span>
                <span className="text-ink-soft">{typeInfo(a.type).label}</span>
              </li>
            )
          })}
        </ul>
      </Sheet>
      {chart.description && <p className="max-w-prose px-4 pt-2 text-ink-soft md:px-0">{chart.description}</p>}
    </section>
  )
}

const PROFIT = new Set(['INCOME', 'EXPENSE'])
/** The other side of every opening balance. The engine fills it. */
const isOpeningAccount = (a: Account) => a.type === 'EQUITY' && /^opening balances?\b/i.test(a.name)
const takesBalance = (a: Account) =>
  !a.placeholder && !a.hidden && a.type !== 'TRADING' && a.type !== 'ROOT' && !isBusinessType(a.type) && !isSecurityType(a.type) && !isOpeningAccount(a)

function OpeningBalances({ fiscalStart, onDone }: { fiscalStart: string; onDone: () => void }) {
  const accounts = useAccounts()
  const main = useMe().data?.currency ?? undefined
  const requestId = useRequestId()
  const [date, setDate] = useState(() => fiscalYearStart(today(), fiscalStart))
  const [typed, setTyped] = useState<Record<string, string>>({})
  const [withProfit, setWithProfit] = useState(false)
  const [wrong, setWrong] = useState<Record<string, string>>({})
  const [saved, setSaved] = useState(false)
  useUnsavedWarning(!saved && Object.values(typed).some((t) => t.trim()))

  const shown = useMemo(
    () => accounts.list.filter((a) => takesBalance(a) && (withProfit || !PROFIT.has(a.type) || typed[a.id]?.trim())),
    [accounts.list, withProfit, typed],
  )

  type Body = { date: string; balances: { account_id: string; amount: Decimal }[] }
  const save = useWrite((body: Body) => api('POST', '/setup/opening_balances', { body: { ...body, request_id: requestId.idFor(body) } }), {
    onSuccess: () => {
      requestId.done()
      setSaved(true)
      toast('Opening balances saved')
    },
    onError: (error, body) => {
      const at = error instanceof ApiError && /^balances\.(\d+)/.exec(error.field ?? '')
      const row = at && body.balances[+at[1]!]
      if (row) setWrong({ [row.account_id]: error.message })
    },
  })

  const submit = () => {
    const problems: Record<string, string> = {}
    const balances: Body['balances'] = []
    for (const account of shown) {
      const text = typed[account.id]?.trim()
      if (!text) continue
      const read = parseInput(text, account.currency)
      const places = currencyPlaces(account.currency)
      const amount = read === null ? null : withPlaces(read, places)
      if (read === null) problems[account.id] = `Enter an amount in ${unitName(account.currency)}, such as 1,250.00.`
      else if (amount === null) problems[account.id] = `${account.currency} amounts have ${places} decimal places.`
      else if (!isZero(amount)) balances.push({ account_id: account.id, amount: isCreditType(account.type) ? negate(amount) : amount })
    }
    const badDate = dateProblem(date)
    if (badDate) problems.date = badDate
    else if (!Object.keys(problems).length && !balances.length) problems.form = 'Enter at least one balance, or finish without them.'
    setWrong(problems)
    if (!Object.keys(problems).length) save.mutate({ date, balances })
  }

  if (saved) {
    return (
      <Sheet>
        <Empty title="This book is ready" action={<Button variant="primary" onClick={onDone}>See the accounts</Button>}>
          The opening balances are in the book. You can change them later like any other transaction.
        </Empty>
      </Sheet>
    )
  }

  const onRow = save.error instanceof ApiError && /^balances\.\d+/.test(save.error.field ?? '')
  return (
    <QueryState query={accounts}>
      {() =>
        shown.length === 0 && !accounts.list.some(takesBalance) ? (
          <Sheet>
            <Empty title="There are no accounts to give a balance" action={<Button variant="primary" onClick={onDone}>Go to accounts</Button>}>
              Add your accounts first. You can come back to this page later.
            </Empty>
          </Sheet>
        ) : (
          <form
            noValidate
            aria-label="Opening balances"
            className="max-w-3xl space-y-4"
            onSubmit={(e) => {
              e.preventDefault()
              submit()
            }}
          >
            <p className="max-w-prose px-4 text-ink-soft md:px-0">
              Enter what each account held at the start of this date, from your bank statements or your old books. Enter what you owe as a positive amount.
              What customers owe you, and what you owe vendors, comes in through invoices and bills.
            </p>
            <div className="flex flex-wrap items-end gap-x-6 gap-y-3 px-4 md:px-0">
              <Field label="Balances as of" error={wrong.date} className="w-44">
                <DateInput value={date} onChange={setDate} />
              </Field>
              <Checkbox
                className="pb-1.5"
                label="Also show income and expenses"
                checked={withProfit}
                onChange={(e) => setWithProfit(e.target.checked)}
              />
            </div>
            <Sheet className="ledger">
              <ul>
                {shown.map((a) => (
                  <li key={a.id} className="border-b border-rule px-4 py-1.5 last:border-0 even:bg-band">
                    <div className="flex items-center gap-3">
                      <div className="min-w-0 flex-1">
                        <label htmlFor={`balance-${a.id}`}>
                          <span className="break-words">{a.full_name}</span>
                          {isCreditType(a.type) && a.type !== 'EQUITY' && a.type !== 'INCOME' && <span className="ml-2 text-sm text-ink-soft">you owe</span>}
                        </label>
                        {!isZero(a.balance) && (
                          <p id={`holds-${a.id}`} className="text-sm text-ink-soft">
                            Holds <Money value={forDisplay(a.balance, a.type)} currency={a.currency} /> now
                          </p>
                        )}
                      </div>
                      {a.currency !== main && <span className="text-ink-soft">{unitName(a.currency)}</span>}
                      <MoneyInput
                        id={`balance-${a.id}`}
                        className="w-36"
                        currency={a.currency}
                        aria-invalid={wrong[a.id] ? true : undefined}
                        aria-describedby={isZero(a.balance) ? undefined : `holds-${a.id}`}
                        value={typed[a.id] ?? ''}
                        onChange={(text) => {
                          // What is on its way to the server must stay what the screen shows.
                          if (save.isPending) return
                          setTyped((t) => ({ ...t, [a.id]: text }))
                          setWrong((w) => ({ ...w, [a.id]: '', form: '' }))
                        }}
                      />
                    </div>
                    {wrong[a.id] && <p className="pt-1 text-right text-sm text-negative">{wrong[a.id]}</p>}
                  </li>
                ))}
              </ul>
            </Sheet>
            {wrong.form && <Notice>{wrong.form}</Notice>}
            {save.error && !onRow && (
              <Notice tone="danger">
                {messageOf(save.error)}
                {save.error instanceof ApiError && save.error.unconfirmed && ' If you save again, nothing will be entered twice.'}
              </Notice>
            )}
            <div className="flex gap-2 px-4 md:px-0">
              <Button type="submit" variant="primary" busy={save.isPending}>
                Save opening balances
              </Button>
              <Button onClick={onDone} disabled={save.isPending}>
                Finish without them
              </Button>
            </div>
          </form>
        )
      }
    </QueryState>
  )
}
