import { createRoute, Link } from '@tanstack/react-router'
import { useState } from 'react'

import { rootRoute } from '@/app/root'
import { AccountDialog } from '@/components/account-dialog'
import { DataTable } from '@/components/data-table'
import { DateInput } from '@/components/date-input'
import { DownloadButton, fileName } from '@/components/download-button'
import { DateText } from '@/components/date-text'
import { EntryForm, EntryRow } from '@/components/entry-row'
import { Money } from '@/components/money'
import { Page, Sheet, ShowMore } from '@/components/page'
import { Empty, ErrorState, Loading, Notice } from '@/components/states'
import { TransactionEditor } from '@/components/transaction-editor'
import { ReconcileMark } from '@/components/transaction-view'
import { Button, Tag } from '@/components/ui'
import { forDisplay, isBusinessType, isSecurityType, typeInfo } from '@/lib/accounts'
import { hasStatements } from '@/lib/bank'
import { isIsoDate } from '@/lib/dates'
import { mayCloseEditor, useIsPhone } from '@/lib/hooks'
import { absolute, sign } from '@/lib/money'
import { useAccounts, useMe, useRegister } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import type { Draft } from '@/lib/splits'
import type { Account, RegisterRow } from '@/lib/types'

export const registerRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/accounts/$accountId',
  component: function RegisterPage() {
    const { accountId } = registerRoute.useParams()
    const accounts = useAccounts()
    const account = accounts.byId.get(accountId)
    if (account) return <Register key={accountId} account={account} />
    if (accounts.isPending) return <Loading />
    if (accounts.error) return <ErrorState error={accounts.error} retry={() => void accounts.refetch()} />
    return (
      <Empty title="This account does not exist" action={<Button asChild><Link to="/accounts">See all accounts</Link></Button>}>
        It may have been deleted.
      </Empty>
    )
  },
})

/** A row being edited, with the list as it was when it was opened, so that nothing moves under the editor. */
type Held = { split: string; rows: RegisterRow[] }

function Register({ account }: { account: Account }) {
  const canEdit = useCan('editor')
  const isPhone = useIsPhone()
  const main = useMe().data?.currency ?? undefined
  const { byId } = useAccounts()
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [held, setHeld] = useState<Held | null>(null)
  const [adding, setAdding] = useState<Draft | 'quick' | null>(null)
  const [editing, setEditing] = useState(false)
  const [more, setMore] = useState(false)
  const range = { date_from: isIsoDate(from) ? from : undefined, date_to: isIsoDate(to) ? to : undefined }
  const query = useRegister(account.id, range)
  const rows = held?.rows ?? query.items
  const info = typeInfo(account.type)
  const path = account.full_name.slice(0, -account.name.length).replace(/:$/, '')
  const parent = account.parent_id ? byId.get(account.parent_id) : undefined

  const quick = canEdit && !account.placeholder && !isBusinessType(account.type) && !isSecurityType(account.type)
  const open = (row: RegisterRow) => {
    if (held?.split === row.split_id || (held && !mayCloseEditor())) return
    setHeld({ split: row.split_id, rows })
  }
  const close = () => setHeld(null)

  const description = (r: RegisterRow) => {
    const memo = r.transaction.splits.find((s) => s.id === r.split_id)?.memo
    return (
      <>
        <button type="button" onClick={() => open(r)} className="text-left underline-offset-2 hover:underline">
          {r.transaction.description || <span className="text-ink-soft">No description</span>}
        </button>
        {memo && <span className="ml-2 text-sm text-ink-soft">{memo}</span>}
        {r.transaction.void && (
          <span className="ml-2">
            <Tag tone="caution">Void</Tag>
          </span>
        )}
      </>
    )
  }
  const mark = (r: RegisterRow) => <ReconcileMark state={r.transaction.splits.find((s) => s.id === r.split_id)?.reconcile ?? 'n'} />
  const inColumn = (r: RegisterRow, side: 1 | -1) =>
    sign(r.amount) === side || (side === 1 && sign(r.amount) === 0) ? (
      <Money value={absolute(r.amount)} currency={account.currency} />
    ) : null
  const balance = (r: RegisterRow) => <Money value={forDisplay(r.running_balance, account.type)} currency={account.currency} />
  const editor = (r: RegisterRow) =>
    held?.split === r.split_id ? <TransactionEditor key={r.split_id} transaction={r.transaction} onSaved={close} onDeleted={close} onCancel={close} /> : null

  const columns = [
    { key: 'date', header: 'Date', className: 'whitespace-nowrap', cell: (r: RegisterRow) => <DateText date={r.transaction.date} /> },
    { key: 'num', header: 'No.', cell: (r: RegisterRow) => <span className="figures whitespace-normal">{r.transaction.num}</span> },
    { key: 'description', header: 'Description', className: 'w-[34%]', cell: description },
    { key: 'transfer', header: 'Other account', className: 'w-[26%]', cell: (r: RegisterRow) => r.transfer_label },
    { key: 'state', header: <span className="sr-only">Reconciled</span>, className: 'w-8', cell: mark },
    { key: 'debit', header: info.debit, align: 'right' as const, className: 'min-w-[6.5rem] xl:min-w-[7rem]', cell: (r: RegisterRow) => inColumn(r, 1) },
    { key: 'credit', header: info.credit, align: 'right' as const, className: 'min-w-[6.5rem] xl:min-w-[7rem]', cell: (r: RegisterRow) => inColumn(r, -1) },
    { key: 'balance', header: 'Balance', align: 'right' as const, className: 'min-w-[8rem]', cell: balance },
  ]

  return (
    <Page
      title={account.name}
      above={
        <>
          <Link to="/accounts" className="underline underline-offset-2">
            Accounts
          </Link>
          {parent && (
            <>
              {' / '}
              <Link to="/accounts/$accountId" params={{ accountId: parent.id }} className="underline underline-offset-2">
                {path}
              </Link>
            </>
          )}
        </>
      }
      aside={
        <p className="text-lg">
          <Money
            className="font-semibold"
            value={forDisplay(account.balance, account.type)}
            currency={account.currency}
            showCurrency={account.currency !== main}
          />{' '}
          <span className="text-base text-ink-soft">
            of which <Money value={forDisplay(account.reconciled_balance, account.type)} currency={account.currency} className="text-inherit" /> reconciled
          </span>
        </p>
      }
      actions={
        <>
          {isPhone && quick && adding === null && (
            <Button variant="primary" onClick={() => setAdding('quick')}>
              Add transaction
            </Button>
          )}
          {isPhone && (
            <Button aria-expanded={more} onClick={() => setMore(!more)}>
              {from || to ? 'Filter and more (dates set)' : 'Filter and more'}
            </Button>
          )}
          {(!isPhone || more) && (
            <>
              <div className="flex w-full items-center gap-2 sm:w-auto">
                <DateInput aria-label="From date" title="From date" className="sm:w-[8.75rem]" value={from} onChange={setFrom} />
                <span className="text-ink-soft">to</span>
                <DateInput aria-label="To date" title="To date" className="sm:w-[8.75rem]" value={to} onChange={setTo} />
              </div>
              <Button asChild>
                <Link to="/search" search={{ account_id: account.id }}>
                  Search this account
                </Link>
              </Button>
              <DownloadButton path={`/accounts/${account.id}/register.csv`} params={range} name={`${fileName(account.name)}.csv`}>
                Download CSV
              </DownloadButton>
              {canEdit && hasStatements(account) && (
                <Button asChild>
                  <Link to="/reconcile/$accountId" params={{ accountId: account.id }}>
                    Reconcile
                  </Link>
                </Button>
              )}
              {canEdit && <Button onClick={() => setEditing(true)}>Edit account</Button>}
            </>
          )}
        </>
      }
    >
      {adding === 'quick' && isPhone && (
        <Sheet className="mb-4">
          <EntryForm account={account} recent={query.items} onSplit={setAdding} />
        </Sheet>
      )}
      {adding !== null && adding !== 'quick' && (
        <Sheet className="mb-4">
          <TransactionEditor start={adding} onSaved={() => setAdding(null)} onCancel={() => setAdding(null)} />
        </Sheet>
      )}
      {canEdit && isBusinessType(account.type) && (
        <Notice tone="info" className="mb-3">
          Invoices, bills and payments fill this account. It cannot be changed by hand.
        </Notice>
      )}

      <Sheet>
        {query.isPending ? (
          <Loading />
        ) : query.error && !rows.length ? (
          <ErrorState error={query.error} retry={() => void query.refetch()} />
        ) : (
          <>
            {(rows.length > 0 || (quick && !isPhone)) && (
              <DataTable
                label={`Transactions in ${account.name}, newest first`}
                columns={columns}
                rows={rows}
                rowKey={(r) => r.split_id}
                entry={quick && adding === null ? <EntryRow hidden={held !== null} account={account} recent={query.items} onSplit={setAdding} columns={columns.length} /> : undefined}
                expanded={editor}
                onRowClick={open}
                rowClassName={(r) => (r.transaction.void ? 'text-ink-soft' : undefined)}
                phone={(r) => (
                  <div className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-3">
                    <span className="min-w-0">{description(r)}</span>
                    <span className="text-right">
                      <Money value={forDisplay(r.amount, account.type)} currency={account.currency} className="font-medium" /> {mark(r)}
                    </span>
                    <span className="flex min-w-0 gap-2.5 text-sm text-ink-soft">
                      <DateText date={r.transaction.date} /> <span className="truncate">{r.transfer_label}</span>
                    </span>
                    <span className="text-right text-sm text-ink-soft">{balance(r)}</span>
                  </div>
                )}
              />
            )}
            {rows.length === 0 && (
              <Empty title={from || to ? 'Nothing in these dates' : 'No transactions yet'}>
                {from || to ? 'Clear the dates to see everything.' : quick ? 'Enter the first one above.' : undefined}
              </Empty>
            )}
            {query.isFetchNextPageError && (
              <Notice tone="danger" className="m-4" actions={<Button size="sm" onClick={() => void query.refetch()}>Refresh the list</Button>}>
                Older transactions could not be loaded, because the list has changed or the server did not answer.
              </Notice>
            )}
            {!held && <ShowMore query={query} label="Show older transactions" />}
          </>
        )}
      </Sheet>
      {editing && <AccountDialog account={account} onClose={() => setEditing(false)} />}
    </Page>
  )
}
