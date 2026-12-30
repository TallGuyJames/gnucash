import { useMutation } from '@tanstack/react-query'
import { createRoute, Link } from '@tanstack/react-router'
import { useState } from 'react'

import { rootRoute } from '@/app/root'
import { DataTable } from '@/components/data-table'
import { DateText } from '@/components/date-text'
import { ConfirmDialog } from '@/components/dialog'
import { NamedMoney } from '@/components/money'
import { Page, Sheet } from '@/components/page'
import { ReconcileSheet } from '@/components/reconcile-sheet'
import { StatementFields, useStatementForm } from '@/components/statement-form'
import { Empty, ErrorState, Loading, Notice, QueryState } from '@/components/states'
import { toast } from '@/components/toast'
import { Button } from '@/components/ui'
import { typeInfo } from '@/lib/accounts'
import { api, ApiError, messageOf } from '@/lib/api'
import { asOnStatement, hasStatements, longDate, nextStatementDate, type PastReconcile, type ReconcileView } from '@/lib/bank'
import { useOpenReconciles, usePastReconciles, useReconcile, useStoreReconcile } from '@/lib/bank-queries'
import { showTime, today } from '@/lib/dates'
import { useAccounts, useWrite } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import type { Account } from '@/lib/types'

export const reconcileListRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/reconcile',
  component: function ReconcileList() {
    const canEdit = useCan('editor')
    const accounts = useAccounts()
    const open = useOpenReconciles()
    const started = new Map((open.data ?? []).map((draft) => [draft.account_id, draft]))
    const link = (a: Account) => (
      <Link to="/reconcile/$accountId" params={{ accountId: a.id }} className="underline underline-offset-2">
        {a.full_name}
      </Link>
    )
    const state = (a: Account) => {
      const draft = started.get(a.id)
      return draft ? (
        <span>
          Started for <DateText date={draft.statement_date} /> by {draft.started_by}
        </span>
      ) : null
    }
    const reconciled = (a: Account) => <NamedMoney value={asOnStatement(a.reconciled_balance, a)} currency={a.currency} />
    return (
      <Page title="Reconcile">
        <p className="max-w-prose px-4 pb-3 text-ink-soft md:px-0">
          Compare an account with its bank or card statement, one line at a time, until both agree. {canEdit ? 'Choose the account the statement is for.' : ''}
        </p>
        <Sheet>
          <QueryState query={accounts}>
            {() => {
              // Bank and card accounts first, and anything already started above all.
              const rank = (a: Account) => (started.has(a.id) ? 0 : ['BANK', 'CREDIT'].includes(a.type) ? 1 : 2)
              const rows = accounts.list.filter((a) => hasStatements(a) || started.has(a.id)).sort((a, b) => rank(a) - rank(b))
              return rows.length ? (
                <DataTable
                  label="Accounts to reconcile"
                  rows={rows}
                  rowKey={(a) => a.id}
                  columns={[
                    { key: 'name', header: 'Account', className: 'w-[40%]', cell: link },
                    { key: 'type', header: 'Type', cell: (a) => typeInfo(a.type).label },
                    { key: 'state', header: 'In progress', className: 'w-[32%]', cell: state },
                    { key: 'reconciled', header: 'Reconciled', align: 'right', cell: reconciled },
                    { key: 'balance', header: 'Balance', align: 'right', cell: (a) => <NamedMoney value={asOnStatement(a.balance, a)} currency={a.currency} /> },
                  ]}
                  phone={(a) => (
                    <div className="space-y-0.5">
                      <div className="flex justify-between gap-3">
                        <span className="min-w-0 break-words">{link(a)}</span>
                        {reconciled(a)}
                      </div>
                      <div className="text-sm text-ink-soft">{state(a) ?? typeInfo(a.type).label}</div>
                    </div>
                  )}
                />
              ) : (
                <Empty title="No accounts to reconcile">Add a bank or card account first.</Empty>
              )
            }}
          </QueryState>
        </Sheet>
      </Page>
    )
  },
})

export const reconcileRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/reconcile/$accountId',
  component: function ReconcilePage() {
    const { accountId } = reconcileRoute.useParams()
    const accounts = useAccounts()
    const account = accounts.byId.get(accountId)
    if (account) return <Reconcile key={accountId} account={account} />
    if (accounts.isPending) return <Loading />
    if (accounts.error) return <ErrorState error={accounts.error} retry={() => void accounts.refetch()} />
    return <Empty title="This account does not exist" action={<Button asChild><Link to="/reconcile">See all accounts</Link></Button>} />
  },
})

function Reconcile({ account }: { account: Account }) {
  const canEdit = useCan('editor')
  const draft = useReconcile(account.id)
  return (
    <Page
      title={`Reconcile ${account.name}`}
      above={
        <>
          <Link to="/reconcile" className="underline underline-offset-2">Reconcile</Link>
          {' / '}
          <Link to="/accounts/$accountId" params={{ accountId: account.id }} className="underline underline-offset-2">Open the account</Link>
        </>
      }
    >
      {canEdit ? (
        <QueryState query={draft}>
          {(view) => (view ? <ReconcileSheet account={account} view={view} reload={() => void draft.refetch()} /> : <Start account={account} retry={() => void draft.refetch()} />)}
        </QueryState>
      ) : (
        <Notice tone="info">You can see past reconciliations. Ask an admin if you need to reconcile.</Notice>
      )}
      <History account={account} />
    </Page>
  )
}

function Start({ account, retry }: { account: Account; retry: () => void }) {
  const past = usePastReconciles(account.id)
  // The first date offered depends on the last statement, so wait for it.
  return (
    <Sheet>
      <QueryState query={past}>
        {({ last_date, items }) => (
          <StartForm key={last_date ?? ''} account={account} last={last_date} balance={items[0]?.reconciled_balance ?? '0'} retry={retry} />
        )}
      </QueryState>
    </Sheet>
  )
}

function StartForm({ account, last, balance, retry }: { account: Account; last: string | null; balance: string; retry: () => void }) {
  const store = useStoreReconcile(account.id)
  const form = useStatementForm(account, nextStatementDate(last, today()))
  const start = useMutation({
    mutationFn: (body: object) => api<ReconcileView>('POST', `/accounts/${account.id}/reconcile`, { body }),
    onSuccess: store,
    onError: (error) => {
      form.refused(error)
      // Someone else started first: show theirs.
      if (error instanceof ApiError && error.status === 409) retry()
    },
  })
  const problem = form.problem(start.error)
  return (
    <form
      noValidate
      className="max-w-md space-y-4 px-4 py-4"
      onSubmit={(e) => {
        e.preventDefault()
        const body = form.read()
        if (body) start.mutate(body)
      }}
    >
      <p>
        {last ? (
          <>
            Last reconciled to <DateText date={last} /> at <NamedMoney value={asOnStatement(balance, account)} currency={account.currency} className="font-medium" />. The next statement should start from that balance.
          </>
        ) : (
          'This account has not been reconciled before. Start with the oldest statement you want to check.'
        )}
      </p>
      <StatementFields form={form} account={account} />
      {problem && <Notice tone="danger">{problem}</Notice>}
      <Button type="submit" variant="primary" busy={start.isPending}>
        Start
      </Button>
    </form>
  )
}

function History({ account }: { account: Account }) {
  const isAdmin = useCan('admin')
  const past = usePastReconciles(account.id)
  const [undoing, setUndoing] = useState<{ date: string; version: string; warning: string } | null>(null)
  const path = `/accounts/${account.id}/reconciliations/undo`

  // Without `confirm` the server changes nothing and answers with what an undo would do.
  const ask = useMutation({
    mutationFn: ({ date, version }: { date: string; version: string }) =>
      api<never>('POST', path, { body: { statement_date: date, version } }).catch((error: unknown) => {
        if (error instanceof ApiError && error.field === 'confirm') return error.message
        throw error
      }),
    onSuccess: (warning, asked) => setUndoing({ ...asked, warning }),
  })
  const run = useWrite((u: { date: string; version: string }) => api<unknown>('POST', path, { body: { statement_date: u.date, version: u.version, confirm: true } }), {
    onSuccess: (_result, u) => {
      toast(`Reconciliation of ${longDate(u.date)} undone`)
      setUndoing(null)
    },
  })

  const undo = (item: PastReconcile, version: string) =>
    isAdmin && item.statement_date && item.statement_date === past.data?.last_date ? (
      <Button size="sm" variant="quiet" busy={ask.isPending} onClick={() => (run.reset(), ask.mutate({ date: item.statement_date!, version }))}>
        Undo
      </Button>
    ) : null
  const date = (item: PastReconcile) => (item.statement_date ? <DateText date={item.statement_date} /> : 'No statement date')
  const who = (item: PastReconcile) => (item.by && item.at ? `${item.by}, ${showTime(item.at)}` : '')
  const balance = (item: PastReconcile) => <NamedMoney value={asOnStatement(item.reconciled_balance, account)} currency={account.currency} />

  return (
    <section className="pt-8">
      <h2 className="px-4 pb-2 font-semibold md:px-0">Past reconciliations</h2>
      {ask.error && <Notice tone="danger" className="mb-3">{messageOf(ask.error)}</Notice>}
      <Sheet>
        <QueryState query={past}>
          {({ items, version }) =>
            items.length ? (
              <DataTable
                label="Past reconciliations, newest first"
                rows={items}
                rowKey={(i) => i.statement_date ?? 'none'}
                columns={[
                  { key: 'date', header: 'Statement date', cell: date },
                  { key: 'count', header: 'Transactions', align: 'right', cell: (i) => <span className="figures">{i.count.toLocaleString()}</span> },
                  { key: 'change', header: 'Change', align: 'right', cell: (i) => <NamedMoney value={asOnStatement(i.change, account)} currency={account.currency} /> },
                  { key: 'balance', header: 'Balance', align: 'right', cell: balance },
                  { key: 'who', header: 'Finished by', className: 'w-[40%] pl-8', cell: who },
                  { key: 'undo', header: <span className="sr-only">Undo</span>, align: 'right', cell: (i) => undo(i, version) },
                ]}
                phone={(i) => (
                  <div className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-3">
                    <span>{date(i)}</span>
                    {balance(i)}
                    <span className="min-w-0 break-words text-sm text-ink-soft">
                      {i.count.toLocaleString()} {i.count === 1 ? 'transaction' : 'transactions'}
                      {who(i) && <span className="block">{who(i)}</span>}
                    </span>
                    {undo(i, version)}
                  </div>
                )}
              />
            ) : (
              <Empty title="None yet">Finished statements are listed here.</Empty>
            )
          }
        </QueryState>
      </Sheet>
      <ConfirmDialog
        open={undoing !== null}
        onClose={() => setUndoing(null)}
        title="Undo this reconciliation?"
        description={undoing?.warning}
        confirmLabel="Undo reconciliation"
        busy={run.isPending}
        error={run.error ? messageOf(run.error) : undefined}
        onConfirm={() => undoing && run.mutate(undoing)}
      />
    </section>
  )
}
