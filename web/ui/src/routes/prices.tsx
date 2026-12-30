import { createRoute } from '@tanstack/react-router'
import { Plus } from 'lucide-react'
import { useState } from 'react'

import { rootRoute } from '@/app/root'
import { DataTable } from '@/components/data-table'
import { DateText } from '@/components/date-text'
import { ConfirmDialog } from '@/components/dialog'
import { Page, Sheet, ShowMore } from '@/components/page'
import { RowMenu } from '@/components/row-menu'
import { PriceDialog, SecurityDialog } from '@/components/security-dialogs'
import { Empty, QueryState } from '@/components/states'
import { toast } from '@/components/toast'
import { Button, Select } from '@/components/ui'
import { unitName } from '@/lib/accounts'
import { api } from '@/lib/api'
import { useSecurities } from '@/lib/investment-queries'
import { showPrice, type Price, type Security } from '@/lib/investments'
import { usePaged, useWrite } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import { outdatedMessage, useRefreshWhenOutdated } from '@/lib/use-refresh'

type Asking = { what: 'price'; commodity?: string } | { what: 'security'; security?: Security } | { what: 'delete'; price: Price }

/** A price can have more places than an amount of money, so it is shown as it is stored. */
const PriceText = ({ price }: { price: Price }) => (
  <span className="figures">
    {showPrice(price.price)} <span className="text-ink-soft">{price.currency}</span>
  </span>
)

export const pricesRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/prices',
  component: function PricesPage() {
    const canEdit = useCan('editor')
    const securities = useSecurities()
    const [asking, setAsking] = useState<Asking | null>(null)
    const [only, setOnly] = useState('')
    const close = () => setAsking(null)
    const show = (id: string) => {
      setOnly(id)
      document.getElementById('price-history')?.scrollIntoView({ block: 'start' })
    }
    const latest = (s: Security) =>
      s.latest_price ? <PriceText price={s.latest_price} /> : <span className="text-ink-soft">No price yet</span>
    const menu = (s: Security) => (
      <RowMenu
        label={`Actions for ${s.symbol}`}
        actions={[
          canEdit ? { label: 'Add a price', run: () => setAsking({ what: 'price', commodity: s.id }) } : null,
          { label: 'Show its prices', run: () => show(s.id) },
          canEdit ? { label: 'Edit', run: () => setAsking({ what: 'security', security: s }) } : null,
        ]}
      />
    )
    return (
      <Page
        title="Prices"
        actions={
          canEdit && (
            <>
              <Button onClick={() => setAsking({ what: 'security' })}>New stock or fund</Button>
              <Button variant="primary" onClick={() => setAsking({ what: 'price' })}>
                <Plus aria-hidden />
                Add a price
              </Button>
            </>
          )
        }
      >
        <div className="space-y-6">
          <section aria-label="Stocks and funds">
            <h2 className="px-4 pb-2 text-lg font-semibold md:px-0">Stocks and funds</h2>
            <Sheet>
              <QueryState query={securities}>
                {({ items }) =>
                  items.length ? (
                    <DataTable
                      label="Stocks and funds"
                      rows={items}
                      rowKey={(s) => s.id}
                      columns={[
                        { key: 'symbol', header: 'Symbol', cell: (s) => <span className="font-medium">{s.symbol}</span> },
                        { key: 'name', header: 'Name', className: 'w-1/2', cell: (s) => s.name },
                        { key: 'exchange', header: 'Exchange', cell: (s) => (s.exchange === 'OTHER' ? '' : s.exchange) },
                        { key: 'price', header: 'Latest price', align: 'right', cell: latest },
                        { key: 'date', header: 'On', cell: (s) => s.latest_price && <DateText date={s.latest_price.date} /> },
                        { key: 'menu', header: <span className="sr-only">Actions</span>, align: 'right', cell: menu },
                      ]}
                      phone={(s) => (
                        <div className="flex items-start gap-2">
                          <div className="min-w-0 flex-1">
                            <div className="flex justify-between gap-3">
                              <span className="font-medium">{s.symbol}</span>
                              {latest(s)}
                            </div>
                            <div className="flex justify-between gap-3 text-sm text-ink-soft">
                              <span className="min-w-0 truncate">{s.name}</span>
                              {s.latest_price && <DateText date={s.latest_price.date} />}
                            </div>
                          </div>
                          {menu(s)}
                        </div>
                      )}
                    />
                  ) : (
                    <Empty title="No stocks or funds yet">Add one here to keep its prices, or under Investments when you own it.</Empty>
                  )
                }
              </QueryState>
            </Sheet>
          </section>
          <PriceHistory only={only} onOnly={setOnly} securities={securities.data?.items ?? []} canEdit={canEdit} onDelete={(price) => setAsking({ what: 'delete', price })} />
        </div>
        {asking?.what === 'price' && <PriceDialog commodity={asking.commodity} onClose={close} />}
        {asking?.what === 'security' && <SecurityDialog security={asking.security} onClose={close} />}
        {asking?.what === 'delete' && <DeletePrice price={asking.price} onClose={close} />}
      </Page>
    )
  },
})

type HistoryProps = { only: string; onOnly: (id: string) => void; securities: Security[]; canEdit: boolean; onDelete: (price: Price) => void }

function PriceHistory({ only, onOnly, securities, canEdit, onDelete }: HistoryProps) {
  const prices = usePaged<Price>(['prices'], '/prices', { commodity: only || undefined, limit: '50' })
  const remove = (p: Price) => canEdit && <RowMenu label={`Actions for ${unitName(p.commodity)} on ${p.date}`} actions={[{ label: 'Delete', danger: true, run: () => onDelete(p) }]} />
  return (
    <section id="price-history" aria-label="All prices">
      <div className="flex items-end justify-between gap-4 pr-4 md:pr-0">
        <h2 className="px-4 pb-2 text-lg font-semibold md:px-0">All prices and exchange rates</h2>
        <Select className="mb-2 w-40" aria-label="Show prices of" value={only} onChange={(e) => onOnly(e.target.value)}>
          <option value="">Everything</option>
          {securities.map((s) => (
            <option key={s.id} value={s.id}>
              {s.symbol}
            </option>
          ))}
        </Select>
      </div>
      <Sheet>
        <QueryState query={prices}>
          {() =>
            prices.items.length ? (
              <>
                <DataTable
                  label="All prices"
                  rows={prices.items}
                  rowKey={(p) => p.id}
                  columns={[
                    { key: 'date', header: 'Date', cell: (p) => <DateText date={p.date} /> },
                    { key: 'of', header: 'Price of', className: 'w-1/2', cell: (p) => unitName(p.commodity) },
                    { key: 'price', header: 'Price', align: 'right', cell: (p) => <PriceText price={p} /> },
                    ...(canEdit ? [{ key: 'menu', header: <span className="sr-only">Actions</span>, align: 'right' as const, cell: remove }] : []),
                  ]}
                  phone={(p) => (
                    <div className="grid grid-cols-[auto_1fr_auto_auto] items-center gap-3">
                      <DateText date={p.date} />
                      <span className="min-w-0 truncate">{unitName(p.commodity)}</span>
                      <PriceText price={p} />
                      {remove(p)}
                    </div>
                  )}
                />
                <ShowMore query={prices} label="Show older prices" />
              </>
            ) : (
              <p className="px-4 py-4 text-ink-soft">No prices yet. Buying and selling shares adds prices too.</p>
            )
          }
        </QueryState>
      </Sheet>
    </section>
  )
}

function DeletePrice({ price, onClose }: { price: Price; onClose: () => void }) {
  const refresh = useRefreshWhenOutdated()
  const remove = useWrite(() => api<unknown>('DELETE', `/prices/${price.id}`, { params: { version: price.version } }), {
    onSuccess: () => (toast('Price deleted'), onClose()),
    onError: refresh,
  })
  return (
    <ConfirmDialog
      open
      onClose={onClose}
      title="Delete this price?"
      description={
        <>
          {unitName(price.commodity)} at <PriceText price={price} /> on <DateText date={price.date} />. Values that use it will change to the next closest price.
        </>
      }
      confirmLabel="Delete price"
      busy={remove.isPending}
      error={outdatedMessage(remove.error)}
      onConfirm={() => remove.mutate(undefined)}
    />
  )
}
