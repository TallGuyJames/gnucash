import { createRoute, Link } from '@tanstack/react-router'
import { ChevronDown, ChevronRight, Plus } from 'lucide-react'
import { useState } from 'react'

import { rootRoute } from '@/app/root'
import { AccountDialog } from '@/components/account-dialog'
import { DataTable } from '@/components/data-table'
import { ConfirmDialog } from '@/components/dialog'
import { Money } from '@/components/money'
import { Page, Sheet } from '@/components/page'
import { RowMenu } from '@/components/row-menu'
import { Empty, Notice, QueryState } from '@/components/states'
import { toast } from '@/components/toast'
import { Button, Checkbox, Tag } from '@/components/ui'
import { forDisplay, treeRows, typeInfo, type TreeRow } from '@/lib/accounts'
import { api } from '@/lib/api'
import { cn } from '@/lib/cn'
import { useAccounts, useMe, useWrite } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import type { Account } from '@/lib/types'
import { outdatedMessage, useRefreshWhenOutdated } from '@/lib/use-refresh'

export const accountsRoute = createRoute({ getParentRoute: () => rootRoute, path: '/accounts', component: Accounts })

type Dialog = { kind: 'new'; parent?: Account } | { kind: 'edit' | 'delete'; account: Account }

const INDENT = ['pl-6', 'pl-12', 'pl-[4.5rem]', 'pl-24', 'pl-[7.5rem]', 'pl-36', 'pl-[10.5rem]']

function Accounts() {
  const accounts = useAccounts()
  const canEdit = useCan('editor')
  const isAdmin = useCan('admin')
  const main = useMe().data?.currency ?? undefined
  const [showHidden, setShowHidden] = useState(false)
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(new Set())
  const [dialog, setDialog] = useState<Dialog | null>(null)
  const close = () => setDialog(null)

  const refresh = useRefreshWhenOutdated()
  const hide = useWrite(
    (a: Account) => api<Account>('PATCH', `/accounts/${a.id}`, { body: { version: a.version, hidden: !a.hidden } }),
    { onSuccess: (a) => toast(a.hidden ? `${a.name} hidden` : `${a.name} shown again`), onError: refresh },
  )
  const remove = useWrite(
    (a: Account) => api<unknown>('DELETE', `/accounts/${a.id}`, { params: { version: a.version } }),
    { onSuccess: (_result, a) => (toast(`${a.name} deleted`), close()), onError: refresh },
  )

  const toggle = (id: string) =>
    setCollapsed((old) => {
      const next = new Set(old)
      if (!next.delete(id)) next.add(id)
      return next
    })

  const name = ({ account: a, depth, hasChildren }: TreeRow) => (
    <span className={cn('relative block', INDENT[Math.min(depth, INDENT.length - 1)])}>
      {hasChildren && (
        <button
          type="button"
          onClick={() => toggle(a.id)}
          aria-expanded={!collapsed.has(a.id)}
          aria-label={`Accounts inside ${a.name}`}
          className="absolute -ml-6 rounded p-0.5 text-ink-soft hover:bg-rule pointer-coarse:-ml-8 pointer-coarse:-mt-2 pointer-coarse:p-2.5"
        >
          {collapsed.has(a.id) ? <ChevronRight className="size-4" /> : <ChevronDown className="size-4" />}
        </button>
      )}
        <Link
          to="/accounts/$accountId"
          params={{ accountId: a.id }}
          className={cn('underline-offset-2 hover:underline pointer-coarse:-my-2 pointer-coarse:inline-block pointer-coarse:py-2', (depth === 0 || hasChildren) && 'font-semibold', a.hidden && 'text-ink-soft')}
        >
          {a.name}
        </Link>
        {a.hidden && (
          <span className="ml-2">
            <Tag>Hidden</Tag>
          </span>
        )}
    </span>
  )

  // A parent shows everything inside it, worked out by the engine.
  const balance = ({ account: a, hasChildren, depth }: TreeRow) => (
    <Money
      value={forDisplay(hasChildren ? (a.total_balance ?? a.balance) : a.balance, a.type)}
      currency={a.currency}
      showCurrency={main !== undefined && a.currency !== main}
      className={cn((depth === 0 || hasChildren) && 'font-semibold')}
    />
  )

  const menu = ({ account: a }: TreeRow) =>
    canEdit && (
      <RowMenu
        label={`Actions for ${a.name}`}
        actions={[
          { label: 'Edit or move', run: () => setDialog({ kind: 'edit', account: a }) },
          { label: 'Add account inside', run: () => setDialog({ kind: 'new', parent: a }) },
          { label: a.hidden ? 'Show again' : 'Hide', run: () => hide.mutate(a) },
          { label: 'Delete', danger: true, run: () => (remove.reset(), setDialog({ kind: 'delete', account: a })) },
        ]}
      />
    )

  const hiddenCount = accounts.list.filter((a) => a.hidden).length

  return (
    <Page
      title="Accounts"
      actions={
        <>
          {hiddenCount > 0 && (
            <Checkbox className="mr-2" checked={showHidden} onChange={(e) => setShowHidden(e.target.checked)} label={`Show hidden (${hiddenCount})`} />
          )}
          {canEdit && (
            <Button variant="primary" onClick={() => setDialog({ kind: 'new' })}>
              <Plus aria-hidden />
              New account
            </Button>
          )}
        </>
      }
    >
      {hide.error && (
        <Notice tone="danger" className="mb-3">
          {outdatedMessage(hide.error)}
        </Notice>
      )}
      <Sheet>
        <QueryState query={accounts}>
          {(list) =>
            list.length === 0 ? (
              <Empty
                title="This book has no accounts yet"
                action={
                  isAdmin && (
                    <Button asChild variant="primary">
                      <Link to="/setup">Set up this book</Link>
                    </Button>
                  )
                }
              >
                Start with the accounts you use most: your bank account, sales, and a few kinds of expense.
              </Empty>
            ) : (
              <DataTable
                label="Accounts and balances"
                rows={treeRows(list, { showHidden, collapsed })}
                rowKey={(r) => r.account.id}
                columns={[
                  { key: 'name', header: 'Account', cell: name, className: 'w-[38%]' },
                  { key: 'code', header: 'Code', cell: (r) => <span className="figures">{r.account.code}</span> },
                  { key: 'type', header: 'Type', className: 'whitespace-nowrap', cell: (r) => typeInfo(r.account.type).label },
                  {
                    key: 'description',
                    header: 'Description',
                    className: 'hidden xl:table-cell w-[28%] text-ink-soft',
                    cell: (r) => (r.account.description === r.account.name ? '' : r.account.description),
                  },
                  { key: 'balance', header: 'Balance', align: 'right', cell: balance },
                  ...(canEdit ? [{ key: 'menu', header: <span className="sr-only">Actions</span>, align: 'right' as const, className: 'w-12', cell: menu }] : []),
                ]}
                phone={(r) => (
                  <div className="flex items-center gap-2">
                    <div className="min-w-0 flex-1">{name(r)}</div>
                    {balance(r)}
                    {menu(r)}
                  </div>
                )}
              />
            )
          }
        </QueryState>
      </Sheet>

      {dialog?.kind === 'new' && <AccountDialog parent={dialog.parent} onClose={close} />}
      {dialog?.kind === 'edit' && <AccountDialog account={dialog.account} onClose={close} />}
      {dialog?.kind === 'delete' && (
        <ConfirmDialog
          open
          onClose={close}
          title={`Delete ${dialog.account.name}?`}
          description="Only an empty account can be deleted. To keep its history and stop using it, hide it instead."
          confirmLabel="Delete account"
          busy={remove.isPending}
          error={outdatedMessage(remove.error)}
          onConfirm={() => remove.mutate(dialog.account)}
        />
      )}
    </Page>
  )
}
