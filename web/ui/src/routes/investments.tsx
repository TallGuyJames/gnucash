import { useQuery } from '@tanstack/react-query'
import { createRoute, Link } from '@tanstack/react-router'
import { useState } from 'react'

import { rootRoute } from '@/app/root'
import { AccountPicker } from '@/components/account-picker'
import { DataTable } from '@/components/data-table'
import { DateText } from '@/components/date-text'
import { FormDialog } from '@/components/dialog'
import { Money } from '@/components/money'
import { Page, Sheet } from '@/components/page'
import { RowMenu } from '@/components/row-menu'
import { PriceDialog, StockAccountDialog } from '@/components/security-dialogs'
import { Empty, Notice, QueryState } from '@/components/states'
import { toast } from '@/components/toast'
import { TradeDialog } from '@/components/trade-dialog'
import { Button, Field, Select, Tag } from '@/components/ui'
import { api, messageOf } from '@/lib/api'
import { today } from '@/lib/dates'
import { useHoldings } from '@/lib/investment-queries'
import { canTakeGain, showPrice, tidyShares, type Holding, type HoldingTotal, type Sale, type TradeKind } from '@/lib/investments'
import { isZero } from '@/lib/money'
import { useWrite } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import type { Page as Items } from '@/lib/types'

type Asking = { what: TradeKind; account?: string } | { what: 'account' } | { what: 'price'; commodity: string } | { what: 'gains'; holding: Holding }

const Unknown = ({ children }: { children: string }) => <span className="text-ink-soft">{children}</span>

export const investmentsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/investments',
  component: function InvestmentsPage() {
    const canEdit = useCan('editor')
    const holdings = useHoldings()
    const [asking, setAsking] = useState<Asking | null>(null)
    const close = () => setAsking(null)
    const any = Boolean(holdings.data?.items.length)
    return (
      <Page
        title="Investments"
        actions={
          canEdit && (
            <>
              <Button onClick={() => setAsking({ what: 'account' })}>New investment account</Button>
              {any && (
                <>
                  <Button onClick={() => setAsking({ what: 'sell' })}>Sell</Button>
                  <Button variant="primary" onClick={() => setAsking({ what: 'buy' })}>
                    Buy
                  </Button>
                </>
              )}
            </>
          )
        }
      >
        <QueryState query={holdings}>
          {({ items, totals }) =>
            items.length ? (
              <div className="space-y-6">
                <Holdings items={items} totals={totals} canEdit={canEdit} ask={setAsking} />
                <Gains />
              </div>
            ) : (
              <Sheet>
                <Empty title="No investments yet" action={canEdit && <Button onClick={() => setAsking({ what: 'account' })}>Add an investment account</Button>}>
                  Add an account for each stock or fund you own. Then record what you buy and sell, and this page shows the value and the gain.
                </Empty>
              </Sheet>
            )
          }
        </QueryState>
        {asking?.what === 'account' && <StockAccountDialog onClose={close} />}
        {asking?.what === 'price' && <PriceDialog commodity={asking.commodity} onClose={close} />}
        {asking?.what === 'gains' && <WorkOutGains holding={asking.holding} onClose={close} />}
        {asking && (asking.what === 'buy' || asking.what === 'sell' || asking.what === 'dividend' || asking.what === 'split') && (
          <TradeDialog kind={asking.what} accountId={asking.account} onClose={close} />
        )}
      </Page>
    )
  },
})

function Holdings({ items, totals, canEdit, ask }: { items: Holding[]; totals: HoldingTotal[]; canEdit: boolean; ask: (a: Asking) => void }) {
  const several = totals.length > 1
  const money = (h: Holding, value: string | null, missing: string) =>
    isZero(h.quantity) && value === null ? null : value === null ? <Unknown>{missing}</Unknown> : <Money value={value} currency={h.currency ?? undefined} showCurrency={several} />
  const name = (h: Holding) => (
    <>
      <Link to="/accounts/$accountId" params={{ accountId: h.account_id }} className="font-medium underline-offset-2 hover:underline">
        {h.symbol}
      </Link>{' '}
      {h.needs_gains && <Tag tone="caution">Gains missing</Tag>}
      <span className="block text-sm text-ink-soft">{h.name}</span>
    </>
  )
  const price = (h: Holding) =>
    h.price ? (
      <>
        <span className="figures">{showPrice(h.price.price)}</span>
        <span className="block text-sm text-ink-soft">
          <DateText date={h.price.date} />
        </span>
        {h.price_outdated && <span className="block text-sm text-caution">From before a stock split</span>}
      </>
    ) : (
      <Unknown>No price</Unknown>
    )
  const menu = (h: Holding) =>
    canEdit && (
      <RowMenu
        label={`Actions for ${h.symbol}`}
        actions={[
          { label: 'Buy', run: () => ask({ what: 'buy', account: h.account_id }) },
          isZero(h.quantity) ? null : { label: 'Sell', run: () => ask({ what: 'sell', account: h.account_id }) },
          { label: 'Record a dividend', run: () => ask({ what: 'dividend', account: h.account_id }) },
          isZero(h.quantity) ? null : { label: 'Record a stock split', run: () => ask({ what: 'split', account: h.account_id }) },
          { label: 'Add a price', run: () => ask({ what: 'price', commodity: h.security }) },
          h.needs_gains ? { label: 'Work out missing gains', run: () => ask({ what: 'gains', holding: h }) } : null,
        ]}
      />
    )
  const missing = 'Unknown'
  return (
    <section aria-label="What you own">
      <h2 className="px-4 pb-2 text-lg font-semibold md:px-0">What you own</h2>
      <Sheet>
        <DataTable
          label="What you own"
          rows={items}
          rowKey={(h) => h.account_id}
          columns={[
            { key: 'name', header: 'Investment', className: 'w-1/3', cell: name },
            { key: 'shares', header: 'Shares', align: 'right', cell: (h) => <span className="figures">{tidyShares(h.quantity)}</span> },
            { key: 'price', header: 'Price', align: 'right', cell: price },
            { key: 'cost', header: 'Cost', align: 'right', cell: (h) => money(h, h.cost, missing) },
            { key: 'value', header: 'Value', align: 'right', cell: (h) => money(h, h.value, missing) },
            { key: 'gain', header: 'Gain', align: 'right', cell: (h) => money(h, h.unrealised_gain, missing) },
            ...(canEdit ? [{ key: 'menu', header: <span className="sr-only">Actions</span>, align: 'right' as const, cell: menu }] : []),
          ]}
          phone={(h) => (
            <div>
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">{name(h)}</div>
                <div className="flex items-start gap-1 text-right">
                  <div>
                    <span className="figures">{tidyShares(h.quantity)} shares</span>
                    {h.price && <span className="figures block text-sm text-ink-soft">at {showPrice(h.price.price)}</span>}
                    {h.price_outdated && <span className="block text-sm text-caution">Price from before a split</span>}
                  </div>
                  {menu(h)}
                </div>
              </div>
              <Figures cost={money(h, h.cost, missing)} value={money(h, h.value, missing)} gain={money(h, h.unrealised_gain, missing)} />
            </div>
          )}
          footer={totals.map((t) => (
            <tr key={t.currency} className="font-semibold">
              <th scope="row" colSpan={3} className="px-2 py-2 pl-4 text-left">
                Total{several && ` in ${t.currency}`}
              </th>
              {[t.cost, t.value, t.unrealised_gain].map((value, i) => (
                <td key={i} className="px-2 py-2 text-right">
                  <span className="grand-total">{value === null ? <Unknown>{missing}</Unknown> : <Money value={value} currency={t.currency} />}</span>
                </td>
              ))}
              {canEdit && <td />}
            </tr>
          ))}
        />
        <PhoneTotals totals={totals} />
        <p className="border-t border-rule px-4 py-3 text-sm text-ink-soft">
          Cost is what you paid for the shares you still have. When you sell, the oldest shares go first. Of several purchases on one day, the last one goes first.
        </p>
      </Sheet>
    </section>
  )
}

const Figures = ({ cost, value, gain }: Record<'cost' | 'value' | 'gain', React.ReactNode>) => (
  <dl className="grid grid-cols-3 gap-2 pt-1 text-right">
    {([['Cost', cost], ['Value', value], ['Gain', gain]] as const).map(([label, figure]) => (
      <div key={label}>
        <dt className="text-xs text-ink-soft">{label}</dt>
        <dd>{figure}</dd>
      </div>
    ))}
  </dl>
)

/** The table footer is for wide screens only. */
const PhoneTotals = ({ totals }: { totals: HoldingTotal[] }) => (
  <div className="md:hidden">
    {totals.map((t) => (
      <div key={t.currency} className="px-4 py-2.5 font-semibold">
        <p>Total in {t.currency}</p>
        <Figures
          cost={t.cost === null ? <Unknown>Unknown</Unknown> : <Money value={t.cost} currency={t.currency} />}
          value={t.value === null ? <Unknown>Unknown</Unknown> : <Money value={t.value} currency={t.currency} />}
          gain={t.unrealised_gain === null ? <Unknown>Unknown</Unknown> : <Money value={t.unrealised_gain} currency={t.currency} />}
        />
      </div>
    ))}
  </div>
)

function Gains() {
  const thisYear = today().slice(0, 4)
  const [year, setYear] = useState(thisYear)
  const query = useQuery({
    queryKey: ['gains', year],
    queryFn: () => api<Items<Sale>>('GET', '/investments/gains', { params: year ? { date_from: `${year}-01-01`, date_to: `${year}-12-31` } : {} }),
    placeholderData: (before) => before,
  })
  const money = (s: Sale, value: string | null) => (value === null ? <Unknown>Not worked out</Unknown> : <Money value={value} currency={s.currency} />)
  const name = (s: Sale) => (
    <Link to="/transactions/$transactionId" params={{ transactionId: s.transaction_id }} className="underline-offset-2 hover:underline">
      {s.account_name.split(':').pop()}
    </Link>
  )
  return (
    <section aria-label="Sales and gains">
      <div className="flex items-end justify-between gap-4 pr-4 md:pr-0">
        <h2 className="px-4 pb-2 text-lg font-semibold md:px-0">Sales and gains</h2>
        <Select className="mb-2 w-32" aria-label="Year" value={year} onChange={(e) => setYear(e.target.value)}>
          <option value="">All years</option>
          {Array.from({ length: 8 }, (_, i) => `${+thisYear - i}`).map((y) => (
            <option key={y} value={y}>
              {y}
            </option>
          ))}
        </Select>
      </div>
      <Sheet>
        <QueryState query={query}>
          {({ items }) =>
            items.length ? (
              <DataTable
                label="Sales and gains"
                rows={items}
                rowKey={(s) => `${s.transaction_id} ${s.account_id}`}
                columns={[
                  { key: 'date', header: 'Date', cell: (s) => <DateText date={s.date} /> },
                  { key: 'name', header: 'Investment', className: 'w-1/3', cell: name },
                  { key: 'shares', header: 'Shares sold', align: 'right', cell: (s) => <span className="figures">{tidyShares(s.shares)}</span> },
                  { key: 'proceeds', header: 'Sold for', align: 'right', cell: (s) => money(s, s.proceeds) },
                  { key: 'cost', header: 'Cost', align: 'right', cell: (s) => money(s, s.cost) },
                  { key: 'gain', header: 'Gain', align: 'right', cell: (s) => money(s, s.gain) },
                ]}
                phone={(s) => (
                  <div>
                    <div className="flex justify-between gap-3">
                      {name(s)}
                      <span className="figures">{tidyShares(s.shares)} shares</span>
                    </div>
                    <DateText date={s.date} />
                    <dl className="grid grid-cols-3 gap-2 pt-1 text-right">
                      {([['Sold for', s.proceeds], ['Cost', s.cost], ['Gain', s.gain]] as const).map(([label, value]) => (
                        <div key={label}>
                          <dt className="text-xs text-ink-soft">{label}</dt>
                          <dd>{money(s, value)}</dd>
                        </div>
                      ))}
                    </dl>
                  </div>
                )}
              />
            ) : (
              <p className="px-4 py-4 text-ink-soft">No sales in this time.</p>
            )
          }
        </QueryState>
        <p className="border-t border-rule px-4 py-3 text-sm text-ink-soft">
          Capital that was returned to you (a return of capital) is not counted in these gains. If you sold after that, the real gain is higher than the one shown.
        </p>
      </Sheet>
    </section>
  )
}

function WorkOutGains({ holding, onClose }: { holding: Holding; onClose: () => void }) {
  const [account, setAccount] = useState<string | null>(null)
  const [checked, setChecked] = useState(false)
  const run = useWrite(() => api<unknown>('POST', '/investments/work-out-gains', { body: { account_id: holding.account_id, gain_account_id: account } }), {
    onSuccess: () => (toast('Gains worked out'), onClose()),
  })
  return (
    <FormDialog
      open
      onClose={onClose}
      title={`Work out gains for ${holding.symbol}`}
      description="Some sales have no gain or loss yet, for example because they came from another program. This adds one to each, selling the oldest shares first, and of several purchases on one day the last one first."
      submitLabel="Work out gains"
      busy={run.isPending}
      error={run.error ? messageOf(run.error) : undefined}
      onSubmit={() => (setChecked(true), account && run.mutate(undefined))}
    >
      <Field label="Gain or loss goes to" error={checked && !account ? 'Choose an account.' : undefined} hint="Usually an income account for capital gains.">
        <AccountPicker allow={canTakeGain} value={account} onChange={setAccount} />
      </Field>
      <Notice>This adds lines to sales in past dates, so reports for those dates change. Capital that was returned to you is not counted, so after that a gain is too low.</Notice>
    </FormDialog>
  )
}
