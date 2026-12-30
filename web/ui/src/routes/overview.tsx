import { createRoute, Link, Navigate } from '@tanstack/react-router'
import type { ReactNode } from 'react'

import { rootRoute } from '@/app/root'
import { Money } from '@/components/money'
import { Page, Sheet } from '@/components/page'
import { Empty, ErrorState, Loading } from '@/components/states'
import { TransactionTable } from '@/components/transaction-table'
import { Button } from '@/components/ui'
import { forDisplay } from '@/lib/accounts'
import { isZero, sign } from '@/lib/money'
import { useAccounts, useBook, useDashboard, useMe, useSearch } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import type { AccountType } from '@/lib/types'

export const overviewRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/',
  component: function OverviewPage() {
    const book = useBook()
    const isAdmin = useCan('admin')
    // A new book has nothing to look at, so an admin starts with setting it up.
    return book.data?.account_count === 0 && isAdmin ? <Navigate to="/setup" replace /> : <Overview />
  },
})

const DAILY: ReadonlySet<AccountType> = new Set(['BANK', 'CASH', 'CREDIT'])

function Overview() {
  const figures = useDashboard()
  const isAdmin = useCan('admin')
  const accounts = useAccounts()
  const main = useMe().data?.currency ?? undefined
  // The dashboard may bring its own list. Until it answers, or if it has none, ask for the newest entries.
  const given = figures.data?.recent
  const latest = useSearch({}, '15', !figures.isPending && !given)
  const recent = given ?? latest.items
  const daily = accounts.list.filter((a) => DAILY.has(a.type) && !a.hidden && !a.placeholder)
  const currency = figures.data?.currency ?? main
  type Total = { label: string; value?: string | null; late?: string | null; to?: '/invoices' | '/bills' }
  // Not taken off what is owed, so it is only worth a line when there is some.
  const unused: Total[] = [
    { label: 'Unused customer credit', value: figures.data?.customer_credit },
    { label: 'Unused vendor credit', value: figures.data?.vendor_credit },
  ]
  const all: Total[] = [
    { label: 'Cash', value: figures.data?.cash },
    { label: 'Customers owe us', value: figures.data?.receivables, late: figures.data?.receivables_overdue, to: '/invoices' },
    { label: 'We owe vendors', value: figures.data?.payables, late: figures.data?.payables_overdue, to: '/bills' },
    ...unused.filter(({ value }) => !value || !isZero(value)),
  ]
  const totals = all.filter(({ value }) => value !== undefined)
  const periods = [
    { title: 'This month', period: figures.data?.month },
    { title: 'This fiscal year', period: figures.data?.fiscal_year },
  ]

  return (
    <Page title="Overview">
      <div className="grid items-start gap-6 xl:grid-cols-[minmax(0,1fr)_21rem]">
        <div className="space-y-6 xl:order-2">
          {totals.length > 0 && (
            <Panel title="Where things stand">
              {totals.map(({ label, value, late, to }) => (
                <Line key={label} label={label}>
                  <span className="text-right">
                    <Figure value={value} currency={currency} className="text-lg font-semibold" />
                    {late && !isZero(late) && to && (
                      <Link to={to} search={{ status: 'overdue' }} className="block text-sm text-caution underline underline-offset-2">
                        <Money value={late} currency={currency} className="text-caution" /> overdue
                      </Link>
                    )}
                  </span>
                </Line>
              ))}
            </Panel>
          )}
          {periods.map(
            ({ title, period }) =>
              period && (
                <Panel key={title} title={title}>
                  <Line label="Income">
                    <Figure value={period.income} currency={currency} />
                  </Line>
                  <Line label="Expenses">
                    <Figure value={period.expense} currency={currency} />
                  </Line>
                  <Line label={period.net && sign(period.net) < 0 ? 'Loss' : 'Profit'}>
                    <Figure value={period.net} currency={currency} className="font-semibold" />
                  </Line>
                </Panel>
              ),
          )}
          {daily.length > 0 && (
            <Panel title="Bank, cash and cards">
              {daily.map((a) => (
                <Line
                  key={a.id}
                  label={
                    <Link to="/accounts/$accountId" params={{ accountId: a.id }} className="underline-offset-2 hover:underline pointer-coarse:-my-2 pointer-coarse:block pointer-coarse:py-2">
                      {a.name}
                    </Link>
                  }
                >
                  <Money value={forDisplay(a.balance, a.type)} currency={a.currency} showCurrency={main !== undefined && a.currency !== main} />
                </Line>
              ))}
            </Panel>
          )}
        </div>
        <Panel title="Recent activity">
          {recent.length > 0 ? (
            <TransactionTable label="Recent activity, newest first" rows={recent} />
          ) : figures.isPending || latest.isLoading ? (
            <Loading />
          ) : latest.error ? (
            <ErrorState error={latest.error} retry={() => void latest.refetch()} />
          ) : (
            <Empty
              title="Nothing entered yet"
              action={
                isAdmin && (
                  <Button asChild>
                    <Link to="/setup" search={{ step: 'balances' }}>
                      Enter opening balances
                    </Link>
                  </Button>
                )
              }
            >
              New transactions will show here. Open an account to enter the first one.
            </Empty>
          )}
        </Panel>
      </div>
    </Page>
  )
}

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div>
      <h2 className="px-4 pb-2 font-semibold md:px-0">{title}</h2>
      <Sheet>{children}</Sheet>
    </div>
  )
}

/** A total that needs an exchange rate the book does not have is left out, never guessed. */
function Figure({ value, currency, className }: { value: string | null | undefined; currency?: string; className?: string }) {
  return value ? <Money value={value} currency={currency} className={className} /> : <span className="text-ink-soft">Needs an exchange rate</span>
}

function Line({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-b border-rule px-4 py-2 last:border-0 even:bg-band">
      <span className="min-w-0">{label}</span>
      {children}
    </div>
  )
}
