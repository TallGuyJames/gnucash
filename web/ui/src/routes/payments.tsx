import { createRoute, Link, useNavigate, useRouter } from '@tanstack/react-router'
import { useState } from 'react'
import { z } from 'zod'

import { rootRoute } from '@/app/root'
import { Attachments } from '@/components/attachments'
import { DocumentLink, OwnerLink, OwnerSelect, PaymentLink } from '@/components/business-links'
import { DataTable, type Column } from '@/components/data-table'
import { DateInput } from '@/components/date-input'
import { DateText } from '@/components/date-text'
import { ConfirmDialog } from '@/components/dialog'
import { Fact } from '@/components/document-view'
import { Money, NamedMoney } from '@/components/money'
import { Page, Sheet, ShowMore } from '@/components/page'
import { PaymentForm } from '@/components/payment-form'
import { Empty, ErrorState, Loading, Notice, QueryState } from '@/components/states'
import { toast } from '@/components/toast'
import { Button, Field, Tag } from '@/components/ui'
import { api } from '@/lib/api'
import { fetchPayment, SIDES, useOpenItems } from '@/lib/business'
import type { Payment } from '@/lib/business-types'
import { isIsoDate } from '@/lib/dates'
import { isZero } from '@/lib/money'
import { usePaged, useWrite } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import { outdatedMessage, useRefreshWhenOutdated } from '@/lib/use-refresh'
import { useQuery } from '@tanstack/react-query'

const id = z.string().optional().catch(undefined)
const day = z.string().refine(isIsoDate).optional().catch(undefined)
const yes = z.boolean().optional().catch(undefined)
const listSearch = z.object({ date_from: day, date_to: day })
const newSearch = z.object({ side: z.enum(['customer', 'vendor']).catch('customer'), owner: id, document: id, refund: yes })
type NewSearch = { side?: 'customer' | 'vendor'; owner?: string; document?: string; refund?: boolean }

const KIND = { payment: 'Payment', refund: 'Refund', credit: 'Credit used' } as const
const titleOf = (p: Payment) =>
  p.kind === 'credit' ? KIND.credit : p.kind === 'refund' ? `Refund ${p.owner_kind === 'customer' ? 'to a customer' : 'from a vendor'}` : SIDES[p.owner_kind].paid

export const paymentsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/payments',
  validateSearch: (s): z.infer<typeof listSearch> => listSearch.parse(s),
  component: function PaymentList() {
    const canEdit = useCan('editor')
    const search = paymentsRoute.useSearch()
    const navigate = paymentsRoute.useNavigate()
    const payments = usePaged<Payment>(['payments'], '/payments', { ...search, limit: '100' })
    const set = (change: typeof search) => void navigate({ search: { ...search, ...change }, replace: true })
    const amount = (p: Payment) => <NamedMoney value={p.amount} currency={p.currency} />
    const what = (p: Payment) => <PaymentLink id={p.id}>{titleOf(p)}</PaymentLink>
    const columns: Column<Payment>[] = [
      { key: 'date', header: 'Date', cell: (p) => <DateText date={p.date} />, className: 'w-28' },
      { key: 'what', header: 'What', cell: what, className: 'w-44' },
      { key: 'number', header: 'Number', cell: (p) => <span className="figures">{p.number}</span>, className: 'w-24' },
      { key: 'who', header: 'Customer or vendor', cell: (p) => <OwnerLink side={SIDES[p.owner_kind]} id={p.owner_id}>{p.owner_name}</OwnerLink> },
      { key: 'account', header: 'Account', cell: (p) => p.account_name },
      { key: 'unused', header: 'Unused', align: 'right', cell: (p) => !isZero(p.unused) && <NamedMoney value={p.unused} currency={p.currency} />, className: 'w-28' },
      { key: 'amount', header: 'Amount', align: 'right', cell: amount, className: 'w-32' },
    ]
    return (
      <Page
        title="Payments"
        actions={
          canEdit && (
            <>
              <Button asChild>
                <Link to="/payments/new" search={{ side: 'vendor' }}>
                  {SIDES.vendor.pay}
                </Link>
              </Button>
              <Button asChild variant="primary">
                <Link to="/payments/new" search={{ side: 'customer' }}>
                  {SIDES.customer.pay}
                </Link>
              </Button>
            </>
          )
        }
      >
        <div className="flex gap-3 px-4 pb-4 md:px-0">
          <Field label="From date" className="w-40">
            <DateInput value={search.date_from ?? ''} onChange={(v) => (v === '' || isIsoDate(v)) && set({ date_from: v || undefined })} />
          </Field>
          <Field label="To date" className="w-40">
            <DateInput value={search.date_to ?? ''} onChange={(v) => (v === '' || isIsoDate(v)) && set({ date_to: v || undefined })} />
          </Field>
        </div>
        <Sheet>
          {payments.isPending ? (
            <Loading />
          ) : payments.error && !payments.items.length ? (
            <ErrorState error={payments.error} retry={() => void payments.refetch()} />
          ) : payments.items.length === 0 ? (
            <Empty title={search.date_from || search.date_to ? 'No payments in these dates' : 'No payments yet'}>Money received from customers and paid to vendors shows here.</Empty>
          ) : (
            <>
              <DataTable
                label="Payments, newest first"
                columns={columns}
                rows={payments.items}
                rowKey={(p) => p.id}
                phone={(p) => (
                  <div className="flex items-baseline justify-between gap-3">
                    <div className="min-w-0">
                      <p className="truncate font-medium">{p.owner_name}</p>
                      <p>{what(p)}</p>
                      <p className="text-ink-soft">
                        <DateText date={p.date} /> {p.number}
                      </p>
                    </div>
                    {amount(p)}
                  </div>
                )}
              />
              <ShowMore query={payments} />
            </>
          )}
        </Sheet>
      </Page>
    )
  },
})

export const newPaymentRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/payments/new',
  validateSearch: (s): NewSearch => newSearch.parse(s),
  component: function NewPayment() {
    const canEdit = useCan('editor')
    const search = newPaymentRoute.useSearch()
    const side = SIDES[search.side ?? 'customer']
    const navigate = newPaymentRoute.useNavigate()
    const router = useRouter()
    const open = useOpenItems(side, search.owner ?? null)
    const refund = Boolean(search.refund)
    const back = () => (router.history.canGoBack() ? router.history.back() : void router.navigate({ to: '/payments' }))
    return (
      <Page
        title={refund ? (side.name === 'customer' ? 'Refund a customer' : 'Refund from a vendor') : side.pay}
        above={
          <Link to="/payments" className="underline underline-offset-2">
            Payments
          </Link>
        }
      >
        {canEdit ? (
          <Sheet>
            <div className="px-4 pt-4">
              <Field label={side.title} className="max-w-md">
                <OwnerSelect
                  side={side}
                  value={search.owner ?? ''}
                  autoFocus={!search.owner}
                  keep={open.data?.owner}
                  onChange={(owner) => void navigate({ search: { side: side.name, refund: search.refund, owner: owner || undefined }, replace: true })}
                />
              </Field>
            </div>
            {search.owner && (
              <QueryState query={open}>
                {(items) => (
                  <PaymentForm
                    key={`${items.owner.id} ${refund}`}
                    side={side}
                    open={items}
                    refund={refund}
                    start={search.document}
                    onCancel={back}
                    onSaved={(saved) => void router.navigate({ to: '/payments/$paymentId', params: { paymentId: saved.id }, replace: true })}
                  />
                )}
              </QueryState>
            )}
            {!search.owner && <p className="px-4 py-4 text-ink-soft">Choose a {side.name} to see what is open.</p>}
          </Sheet>
        ) : (
          <Notice tone="info">You can look at this book, but not change it. Ask an admin if you need to.</Notice>
        )}
      </Page>
    )
  },
})

export const paymentRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/payments/$paymentId',
  component: function PaymentPage() {
    const { paymentId } = paymentRoute.useParams()
    const payment = useQuery({ queryKey: ['payments', 'one', paymentId], queryFn: () => fetchPayment(paymentId) })
    return payment.data ? (
      <PaymentDetails payment={payment.data} />
    ) : (
      <Page title="Payment">
        <Sheet>
          <QueryState query={payment}>{() => null}</QueryState>
        </Sheet>
      </Page>
    )
  },
})

function PaymentDetails({ payment: p }: { payment: Payment }) {
  const canEdit = useCan('editor')
  const navigate = useNavigate()
  const side = SIDES[p.owner_kind]
  const [asking, setAsking] = useState<'delete' | string | null>(null)
  const [deleted, setDeleted] = useState(false)
  const from = p.documents.find((d) => d.id === asking)

  const refresh = useRefreshWhenOutdated()
  const unapply = useWrite((document_id: string) => api<Payment>('POST', `/payments/${p.id}/unapply`, { body: { version: p.version, document_id } }), {
    onSuccess: () => (toast('Kept as credit'), setAsking(null)),
    onError: refresh,
  })
  const remove = useWrite(
    () => api<void>('DELETE', `/payments/${p.id}`, { params: { version: p.version, confirm_reconciled: p.reconciled || undefined } }),
    {
      onSuccess: () => {
        setDeleted(true)
        toast(p.kind === 'credit' ? 'Credit taken back' : `${KIND[p.kind]} deleted`)
        void navigate({ to: side.name === 'customer' ? '/customers/$ownerId' : '/vendors/$ownerId', params: { ownerId: p.owner_id }, replace: true })
      },
      onError: refresh,
    },
  )
  if (deleted) return null

  return (
    <Page
      title={titleOf(p)}
      above={
        <Link to="/payments" className="underline underline-offset-2">
          Payments
        </Link>
      }
      aside={
        <span className="flex items-baseline gap-3">
          <span>
            <Money value={p.amount} currency={p.currency} className="text-lg font-semibold" /> <span className="text-ink-soft">{p.currency}</span>
          </span>
          {p.reconciled && <Tag>Reconciled</Tag>}
        </span>
      }
      actions={
        canEdit && (
          <Button className="text-negative" onClick={() => (remove.reset(), setAsking('delete'))}>
            {p.kind === 'credit' ? 'Take the credit back' : 'Delete'}
          </Button>
        )
      }
    >
      <Sheet>
        <div className="space-y-5 px-4 py-4">
          <dl className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-3 lg:grid-cols-5">
            <Fact label={side.title}>
              <OwnerLink side={side} id={p.owner_id}>
                {p.owner_name}
              </OwnerLink>
            </Fact>
            <Fact label="Date">
              <DateText date={p.date} />
            </Fact>
            {p.account_id && (
              <Fact label="Account">
                <Link to="/accounts/$accountId" params={{ accountId: p.account_id }} className="underline-offset-2 hover:underline">
                  {p.account_name}
                </Link>
              </Fact>
            )}
            {p.transfer_currency && p.transfer_currency !== p.currency && (
              <Fact label={`Amount in ${p.transfer_currency}`}>
                <Money value={p.transfer_amount} currency={p.transfer_currency} />
              </Fact>
            )}
            {p.number && <Fact label="Check number">{p.number}</Fact>}
            {p.memo && <Fact label="Memo">{p.memo}</Fact>}
          </dl>
          <ul className="ledger max-w-2xl">
            {p.documents.map((d) => (
              <li key={d.id} className="flex items-center justify-between gap-4 border-t border-rule py-1.5">
                <DocumentLink kind={d.kind} id={d.id}>
                  {d.label}
                </DocumentLink>
                <span className="flex items-center gap-3">
                  <NamedMoney value={d.amount} currency={p.currency} />
                  {canEdit && p.kind === 'payment' && (
                    <Button size="sm" aria-label={`Take this off ${d.label}`} onClick={() => (unapply.reset(), setAsking(d.id))}>
                      Take off
                    </Button>
                  )}
                </span>
              </li>
            ))}
            {!isZero(p.unused) && (
              <li className="flex items-center justify-between gap-4 border-t border-rule py-1.5">
                <span>Not used yet, kept as credit</span>
                <NamedMoney value={p.unused} currency={p.currency} />
              </li>
            )}
          </ul>
        </div>
      </Sheet>
      <Sheet className="mt-4">
        <Attachments kind="transaction" id={p.id} />
      </Sheet>
      <ConfirmDialog
        open={from !== undefined}
        onClose={() => setAsking(null)}
        title={`Take this payment off ${from?.label ?? ''}?`}
        description={`The ${side.document} will be open again. The money stays as credit for ${p.owner_name}.`}
        confirmLabel="Take off"
        danger={false}
        busy={unapply.isPending}
        error={outdatedMessage(unapply.error)}
        onConfirm={() => from && unapply.mutate(from.id)}
      />
      <ConfirmDialog
        open={asking === 'delete'}
        onClose={() => setAsking(null)}
        title={p.kind === 'credit' ? 'Take this credit back?' : `Delete this ${p.kind}?`}
        description={`${p.documents.length ? 'What it settled will be open again. ' : ''}${p.kind === 'credit' ? 'No money moves.' : `It also leaves ${p.account_name}.`}${
          p.reconciled ? ' It has been reconciled, so that reconciliation will no longer be right.' : ''
        }`}
        confirmLabel={p.kind === 'credit' ? 'Take it back' : `Delete ${p.kind}`}
        busy={remove.isPending}
        error={outdatedMessage(remove.error)}
        onConfirm={() => remove.mutate(undefined)}
      />
    </Page>
  )
}
