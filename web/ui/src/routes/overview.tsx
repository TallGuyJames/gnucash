import { createRoute, Link, Navigate } from '@tanstack/react-router'
import type { ReactNode } from 'react'

import { rootRoute } from '@/app/root'
import { Money } from '@/components/money'
import { Page, Sheet } from '@/components/page'
import { Empty, ErrorState, Loading } from '@/components/states'
import { TransactionTable } from '@/components/transaction-table'
import { forDisplay } from '@/lib/accounts'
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
  const accounts = useAccounts()
  const main = useMe().data?.currency ?? undefined
  // The dashboard may bring its own list. Until it answers, or if it has none, ask for the newest entries.
  const given = figures.data?.recent
  const latest = useSearch({}, '15', !figures.isPending && !given)
  const recent = given ?? latest.items
  const daily = accounts.list.filter((a) => DAILY.has(a.type) && !a.hidden && !a.placeholder)
  const totals = (
    [
      ['Cash', figures.data?.cash, 'ASSET'],
      ['Customers owe us', figures.data?.receivables, 'RECEIVABLE'],
      ['We owe vendors', figures.data?.payables, 'PAYABLE'],
    ] as const
  ).filter(([, value]) => value !== null && value !== undefined)

  return (
    <Page title="Overview">
      <div className="grid items-start gap-6 xl:grid-cols-[minmax(0,1fr)_21rem]">
        <div className="space-y-6 xl:order-2">
          {totals.length > 0 && (
            <Panel title="Where things stand">
              {totals.map(([label, value, type]) => (
                <Line key={label} label={label}>
                  <Money value={forDisplay(value!, type)} currency={figures.data?.currency ?? main} className="text-lg font-semibold" />
                </Line>
              ))}
            </Panel>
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
            <Empty title="Nothing entered yet">New transactions will show here. Open an account to enter the first one.</Empty>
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

function Line({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-b border-rule px-4 py-2 last:border-0 even:bg-band">
      <span className="min-w-0">{label}</span>
      {children}
    </div>
  )
}
