import { createRoute, Link, useNavigate } from '@tanstack/react-router'
import { Plus } from 'lucide-react'
import { useState, type ReactNode } from 'react'

import { rootRoute } from '@/app/root'
import { Attachments } from '@/components/attachments'
import { DocumentLink, OwnerLink, PaymentLink } from '@/components/business-links'
import { DataTable, type Column } from '@/components/data-table'
import { DateText } from '@/components/date-text'
import { DocumentTable } from '@/components/document-table'
import { Fact } from '@/components/document-view'
import { Money, NamedMoney } from '@/components/money'
import { OwnerDialog } from '@/components/owner-dialog'
import { Page, Sheet, ShowMore } from '@/components/page'
import { Empty, ErrorState, Loading, QueryState } from '@/components/states'
import { Button, Checkbox, Field, Input, Tag } from '@/components/ui'
import { SIDES, useDirect, useDocuments, useOpenItems, useOwners, useTaxTables, useTerms, type Side } from '@/lib/business'
import type { ActivityRow, DirectRow, OpenItems, Owner } from '@/lib/business-types'
import { useDebounced } from '@/lib/hooks'
import { absolute, isZero, sign } from '@/lib/money'
import { usePaged } from '@/lib/queries'
import { useCan } from '@/lib/roles'

export const customersRoute = createRoute({ getParentRoute: () => rootRoute, path: '/customers', component: () => <OwnerList side={SIDES.customer} /> })
export const vendorsRoute = createRoute({ getParentRoute: () => rootRoute, path: '/vendors', component: () => <OwnerList side={SIDES.vendor} /> })
export const customerRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/customers/$ownerId',
  component: function CustomerPage() {
    const { ownerId } = customerRoute.useParams()
    return <OwnerPage key={ownerId} side={SIDES.customer} id={ownerId} />
  },
})
export const vendorRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/vendors/$ownerId',
  component: function VendorPage() {
    const { ownerId } = vendorRoute.useParams()
    return <OwnerPage key={ownerId} side={SIDES.vendor} id={ownerId} />
  },
})

function OwnerList({ side }: { side: Side }) {
  const canEdit = useCan('editor')
  const navigate = useNavigate()
  const [text, setText] = useState('')
  const [all, setAll] = useState(false)
  const [adding, setAdding] = useState(false)
  const words = useDebounced(text.trim())
  const owners = useOwners(side, { text: words || undefined, active: all ? undefined : 'true' })

  const amount = (o: Owner, value: string) => !isZero(value) && <NamedMoney value={value} currency={o.currency} />
  const name = (o: Owner) => (
    <>
      <OwnerLink side={side} id={o.id}>
        {o.name}
      </OwnerLink>
      {!o.active && (
        <span className="ml-2">
          <Tag>Inactive</Tag>
        </span>
      )}
    </>
  )
  const columns: Column<Owner>[] = [
    { key: 'name', header: 'Name', cell: name },
    { key: 'number', header: 'Number', cell: (o) => <span className="figures text-ink-soft">{o.number}</span>, className: 'w-28' },
    { key: 'contact', header: 'Contact', cell: (o) => o.address.name },
    { key: 'phone', header: 'Phone', cell: (o) => <span className="figures">{o.address.phone}</span>, className: 'w-36' },
    { key: 'email', header: 'Email', cell: (o) => <span className="block max-w-56 truncate" title={o.address.email}>{o.address.email}</span> },
    { key: 'credit', header: 'Unused payments', align: 'right', cell: (o) => amount(o, o.unused_credit), className: 'w-36' },
    { key: 'balance', header: side.owed, align: 'right', cell: (o) => amount(o, o.balance) || <span className="text-ink-soft">None</span>, className: 'w-36' },
  ]

  return (
    <Page
      title={side.ownersTitle}
      actions={
        canEdit && (
          <Button variant="primary" onClick={() => setAdding(true)}>
            <Plus aria-hidden />
            New {side.name}
          </Button>
        )
      }
    >
      <div className="flex flex-wrap items-end gap-x-5 gap-y-2 px-4 pb-4 md:px-0">
        <Field label="Find" className="w-72 max-w-full">
          <Input type="search" placeholder="Name, number, contact, phone or email" value={text} onChange={(e) => setText(e.target.value)} />
        </Field>
        <Checkbox className="pb-1.5" label="Show inactive" checked={all} onChange={(e) => setAll(e.target.checked)} />
      </div>
      <Sheet>
        {owners.isPending ? (
          <Loading />
        ) : owners.error && !owners.items.length ? (
          <ErrorState error={owners.error} retry={() => void owners.refetch()} />
        ) : owners.items.length === 0 ? (
          words ? (
            <Empty title="Nobody matches">Try fewer letters, or show inactive ones too.</Empty>
          ) : (
            <Empty title={`No ${side.owners} yet`}>Add one to start entering {side.documents}.</Empty>
          )
        ) : (
          <>
            <DataTable
              label={side.ownersTitle}
              columns={columns}
              rows={owners.items}
              rowKey={(o) => o.id}
              phone={(o) => (
                <div className="flex items-baseline justify-between gap-3">
                  <div className="min-w-0">
                    <p className="font-medium">{name(o)}</p>
                    <p className="truncate text-ink-soft">{o.address.phone || o.address.email || o.number}</p>
                  </div>
                  {amount(o, o.balance)}
                </div>
              )}
            />
            <ShowMore query={owners} />
          </>
        )}
      </Sheet>
      {adding && (
        <OwnerDialog
          side={side}
          onClose={() => setAdding(false)}
          onSaved={(saved) => void navigate({ to: side.name === 'customer' ? '/customers/$ownerId' : '/vendors/$ownerId', params: { ownerId: saved.id } })}
        />
      )}
    </Page>
  )
}

const BackToList = ({ side }: { side: Side }) => (
  <Link to={side.name === 'customer' ? '/customers' : '/vendors'} className="underline underline-offset-2">
    {side.ownersTitle}
  </Link>
)

function OwnerPage({ side, id }: { side: Side; id: string }) {
  const open = useOpenItems(side, id)
  return open.data ? (
    <OwnerDetails side={side} open={open.data} />
  ) : (
    <Page title={side.title} above={<BackToList side={side} />}>
      <Sheet>
        <QueryState query={open}>{() => null}</QueryState>
      </Sheet>
    </Page>
  )
}

const KIND: Record<ActivityRow['kind'], string> = { invoice: 'Invoice', bill: 'Bill', credit_note: 'Credit note', payment: 'Payment', refund: 'Refund' }

function OwnerDetails({ side, open }: { side: Side; open: OpenItems }) {
  const { owner: o, documents, credits } = open
  const canEdit = useCan('editor')
  const [editing, setEditing] = useState(false)
  const drafts = useDocuments(side, { owner_id: o.id, status: 'draft' })
  const activity = usePaged<ActivityRow>([side.owners, 'activity', o.id], `/${side.owners}/${o.id}/activity`, { limit: '50' })
  const direct = useDirect(side, o.id)
  const terms = useTerms().data?.find((t) => t.id === o.terms_id)
  const tax = useTaxTables().data?.find((t) => t.id === o.tax_table_id)
  const activityLink = (r: ActivityRow) => {
    const text = `${KIND[r.kind]} ${r.number}`.trim()
    return r.kind === 'payment' || r.kind === 'refund' ? <PaymentLink id={r.id}>{text}</PaymentLink> : <DocumentLink kind={side.document} id={r.id}>{text}</DocumentLink>
  }
  const columns: Column<ActivityRow>[] = [
    { key: 'date', header: 'Date', cell: (r) => <DateText date={r.date} />, className: 'w-28' },
    { key: 'what', header: 'What', cell: activityLink },
    { key: 'amount', header: 'Amount', align: 'right', cell: (r) => <NamedMoney value={r.amount} currency={o.currency} />, className: 'w-32' },
    { key: 'balance', header: 'Balance', align: 'right', cell: (r) => <NamedMoney value={r.running_balance} currency={o.currency} />, className: 'w-32' },
  ]
  const directLink = (r: DirectRow) => (
    <Link to="/transactions/$transactionId" params={{ transactionId: r.transaction_id }} className="underline-offset-2 hover:underline">
      {r.memo || r.number || 'Transaction'}
    </Link>
  )
  const directColumns: Column<DirectRow>[] = [
    { key: 'date', header: 'Date', cell: (r) => <DateText date={r.date} />, className: 'w-28' },
    { key: 'what', header: 'What', cell: directLink },
    { key: 'account', header: 'Account', cell: (r) => r.accounts.join(', ') },
    { key: 'amount', header: 'Amount', align: 'right', cell: (r) => <NamedMoney value={r.amount} currency={o.currency} />, className: 'w-32' },
  ]
  const address = [o.address.line1, o.address.line2, o.address.line3, o.address.line4].filter(Boolean)
  const shipping = o.shipping_address && [o.shipping_address.name, o.shipping_address.line1, o.shipping_address.line2, o.shipping_address.line3, o.shipping_address.line4].filter(Boolean)

  return (
    <Page
      title={o.name}
      above={<BackToList side={side} />}
      aside={
        <span className="flex flex-wrap items-baseline gap-x-4">
          <span>
            <span className="text-ink-soft">{sign(o.balance) < 0 ? 'In credit' : side.owed}</span>{' '}
            <Money value={absolute(o.balance)} currency={o.currency} className="text-lg font-semibold" /> <span className="text-ink-soft">{o.currency}</span>
          </span>
          {!o.active && <Tag>Inactive</Tag>}
        </span>
      }
      actions={
        <>
          <Button asChild>
            <Link to="/reports/$reportId" params={{ reportId: side.report }} search={{ with: { [side.name]: o.id } }}>
              Statement
            </Link>
          </Button>
          {canEdit && (
            <>
              <Button onClick={() => setEditing(true)}>Edit</Button>
              <Button asChild>
                <Link to="/payments/new" search={{ side: side.name, owner: o.id }}>
                  {side.pay}
                </Link>
              </Button>
              <Button asChild variant="primary">
                <Link to={side.name === 'customer' ? '/invoices/new' : '/bills/new'} search={{ owner: o.id }}>
                  <Plus aria-hidden />
                  New {side.document}
                </Link>
              </Button>
            </>
          )}
        </>
      }
    >
      <div className="grid items-start gap-6 xl:grid-cols-[minmax(0,1fr)_19rem]">
        <div className="min-w-0 space-y-6">
          {drafts.items.length > 0 && (
            <Panel title="Drafts">
              <DocumentTable side={side} rows={drafts.items} label="Drafts" showOwner={false} />
            </Panel>
          )}
          <Panel
            title={`Open ${side.documents}`}
            aside={
              <Link to={side.name === 'customer' ? '/invoices' : '/bills'} search={{ owner_id: o.id }} className="underline underline-offset-2">
                All {side.documents}
              </Link>
            }
          >
            {documents.length ? <DocumentTable side={side} rows={documents} label={`Open ${side.documents}`} showOwner={false} /> : <p className="px-4 py-3 text-ink-soft">Nothing is waiting to be paid.</p>}
          </Panel>
          {credits.length > 0 && (
            <Panel
              title="Unused credit"
              aside={
                canEdit && (
                  <Link to="/payments/new" search={{ side: side.name, owner: o.id, refund: true }} className="underline underline-offset-2">
                    Refund
                  </Link>
                )
              }
            >
              <ul className="ledger">
                {credits.map((c) => (
                  <li key={c.id} className="flex items-baseline justify-between gap-3 border-b border-rule px-4 py-2 last:border-0 even:bg-band">
                    <span>
                      <DateText date={c.date} />{' '}
                      {c.kind === 'credit_note' ? (
                        <DocumentLink kind={side.document} id={c.id}>
                          Credit note {c.number}
                        </DocumentLink>
                      ) : (
                        <PaymentLink id={c.id}>{`Payment ${c.number}`.trim()}</PaymentLink>
                      )}
                    </span>
                    <NamedMoney value={c.available} currency={o.currency} />
                  </li>
                ))}
              </ul>
            </Panel>
          )}
          {direct.error && !direct.items.length ? (
            <Panel title={side.direct}>
              <ErrorState error={direct.error} retry={() => void direct.refetch()} />
            </Panel>
          ) : (
            direct.items.length > 0 && (
              <Panel title={side.direct}>
                <p className="px-4 pt-3 text-ink-soft">Transactions whose description is exactly “{o.name}”.</p>
                <dl aria-label="Total per year" className="flex flex-wrap gap-x-6 gap-y-1 px-4 py-3">
                  {direct.years.map((y) => (
                    <div key={y.year} className="flex gap-2">
                      <dt className="text-ink-soft">{y.year}</dt>
                      <dd className="font-semibold">
                        <NamedMoney value={y.total} currency={o.currency} />
                      </dd>
                    </div>
                  ))}
                </dl>
                <DataTable
                  label={`${side.direct}, newest first`}
                  columns={directColumns}
                  rows={direct.items}
                  rowKey={(r) => r.transaction_id}
                  phone={(r) => (
                    <div className="flex items-baseline justify-between gap-3">
                      <div className="min-w-0">
                        <p className="break-words">{directLink(r)}</p>
                        <p className="text-ink-soft">
                          <DateText date={r.date} />
                        </p>
                      </div>
                      <NamedMoney value={r.amount} currency={o.currency} />
                    </div>
                  )}
                />
                <ShowMore query={direct} />
              </Panel>
            )
          )}
          <Panel title="Activity">
            {activity.isPending ? (
              <Loading />
            ) : activity.error && !activity.items.length ? (
              <ErrorState error={activity.error} retry={() => void activity.refetch()} />
            ) : activity.items.length === 0 ? (
              <Empty title="Nothing posted yet">Posted {side.documents} and payments show here, with the balance after each.</Empty>
            ) : (
              <>
                <DataTable
                  label="Activity, newest first"
                  columns={columns}
                  rows={activity.items}
                  rowKey={(r) => r.transaction_id}
                  phone={(r) => (
                    <div className="flex items-baseline justify-between gap-3">
                      <div>
                        <p>{activityLink(r)}</p>
                        <p className="text-ink-soft">
                          <DateText date={r.date} />
                        </p>
                      </div>
                      <div className="text-right">
                        <NamedMoney value={r.amount} currency={o.currency} />
                        <p className="text-sm text-ink-soft">
                          Balance <NamedMoney value={r.running_balance} currency={o.currency} />
                        </p>
                      </div>
                    </div>
                  )}
                />
                <ShowMore query={activity} />
              </>
            )}
          </Panel>
        </div>
        <div className="space-y-6">
          <Panel title="Details">
            <dl className="space-y-3 px-4 py-3">
              <Fact label="Number">{o.number}</Fact>
              {o.address.name && <Fact label="Contact person">{o.address.name}</Fact>}
              {o.address.phone && <Fact label="Phone">{o.address.phone}</Fact>}
              {o.address.fax && <Fact label="Fax">{o.address.fax}</Fact>}
              {o.address.email && (
                <Fact label="Email">
                  <a href={`mailto:${encodeURIComponent(o.address.email)}`} className="underline-offset-2 hover:underline">
                    {o.address.email}
                  </a>
                </Fact>
              )}
              {address.length > 0 && (
                <Fact label={side.name === 'customer' ? 'Billing address' : 'Address'}>
                  <span className="whitespace-pre-line">{address.join('\n')}</span>
                </Fact>
              )}
              {shipping && shipping.length > 0 && (
                <Fact label="Shipping address">
                  <span className="whitespace-pre-line">{shipping.join('\n')}</span>
                </Fact>
              )}
              <Fact label="Payment terms">{terms?.name ?? 'None'}</Fact>
              <Fact label="Tax">{tax?.name ?? 'The book’s usual tax'}</Fact>
              {o.credit_limit && !isZero(o.credit_limit) && (
                <Fact label="Credit limit">
                  <NamedMoney value={o.credit_limit} currency={o.currency} />
                </Fact>
              )}
              {o.notes && (
                <Fact label="Notes">
                  <span className="whitespace-pre-line">{o.notes}</span>
                </Fact>
              )}
            </dl>
          </Panel>
          <Sheet>
            <Attachments kind={side.name} id={o.id} />
          </Sheet>
        </div>
      </div>
      {editing && <OwnerDialog side={side} owner={o} onClose={() => setEditing(false)} />}
    </Page>
  )
}

function Panel({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section aria-label={title}>
      <div className="flex items-baseline justify-between px-4 pb-2 md:px-0">
        <h2 className="font-semibold">{title}</h2>
        {aside}
      </div>
      <Sheet>{children}</Sheet>
    </section>
  )
}
