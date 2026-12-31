import { createRoute, Link } from '@tanstack/react-router'
import { useState } from 'react'

import { rootRoute } from '@/app/root'
import { DataTable } from '@/components/data-table'
import { DateInput } from '@/components/date-input'
import { Page, Sheet, ShowMore } from '@/components/page'
import { Empty, ErrorState, Loading } from '@/components/states'
import { Field, Select, Tag } from '@/components/ui'
import { changes, subject, whatHappened } from '@/lib/audit'
import { isIsoDate, showTime } from '@/lib/dates'
import { useAudit, useUsers } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import type { AuditEntry } from '@/lib/types'
import { AdminsOnly } from './users'

export const historyRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/history',
  component: function HistoryPage() {
    return useCan('admin') ? <HistoryLog /> : <AdminsOnly title="History" />
  },
})

const KINDS = [
  ['transactions', 'Transactions'],
  ['accounts', 'Accounts'],
  ['reconcile', 'Reconciliations'],
  ['import', 'Statement imports'],
  ['customers', 'Customers'],
  ['quotes', 'Quotes'],
  ['invoices', 'Invoices'],
  ['payments', 'Payments'],
  ['vendors', 'Vendors'],
  ['bills', 'Bills'],
  ['scheduled', 'Schedules'],
  ['budgets', 'Budgets'],
  ['investments', 'Investments'],
  ['prices', 'Prices'],
  ['users', 'People'],
] as const

function HistoryLog() {
  const users = useUsers()
  const [email, setEmail] = useState('')
  const [op, setOp] = useState('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [open, setOpen] = useState<string | null>(null)
  const log = useAudit({ email, op, date_from: isIsoDate(from) ? from : undefined, date_to: isIsoDate(to) ? to : undefined })

  const what = (e: AuditEntry) => (
    <>
      <button type="button" aria-expanded={open === `${e.id}`} onClick={() => toggle(e)} className="text-left underline-offset-2 hover:underline">
        {whatHappened(e.op)}
      </button>
      {e.outcome === 'unknown' && (
        <span className="ml-2">
          <Tag tone="caution">Not confirmed</Tag>
        </span>
      )}
    </>
  )
  const toggle = (e: AuditEntry) => setOpen(open === `${e.id}` ? null : `${e.id}`)

  return (
    <Page
      title="History"
      actions={
        <div className="grid w-full grid-cols-2 gap-3 sm:flex">
          <Field label="Who">
            <Select value={email} onChange={(e) => setEmail(e.target.value)}>
              <option value="">Everyone</option>
              {users.data?.map((u) => (
                <option key={u.email}>{u.email}</option>
              ))}
            </Select>
          </Field>
          <Field label="What">
            <Select value={op} onChange={(e) => setOp(e.target.value)}>
              <option value="">Everything</option>
              {KINDS.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="From date">
            <DateInput value={from} onChange={setFrom} />
          </Field>
          <Field label="To date">
            <DateInput value={to} onChange={setTo} />
          </Field>
        </div>
      }
    >
      <Sheet>
        {log.isPending ? (
          <Loading />
        ) : log.error && !log.items.length ? (
          <ErrorState error={log.error} retry={() => void log.refetch()} />
        ) : log.items.length === 0 ? (
          <Empty title="No changes found">Every change to the book is listed here, with who made it.</Empty>
        ) : (
          <>
            <DataTable
              label="Changes, newest first"
              rows={log.items}
              rowKey={(e) => `${e.id}`}
              onRowClick={toggle}
              expanded={(e) => (open === `${e.id}` ? <Detail entry={e} onClose={() => setOpen(null)} /> : null)}
              columns={[
                { key: 'at', header: 'When', className: 'whitespace-nowrap', cell: (e) => <span className="figures">{showTime(e.at)}</span> },
                { key: 'what', header: 'What', className: 'whitespace-nowrap', cell: what },
                { key: 'subject', header: 'Which', className: 'w-1/2', cell: subject },
                { key: 'who', header: 'Who', cell: (e) => e.email },
              ]}
              phone={(e) => (
                <>
                  <p>
                    {what(e)}
                    {subject(e) && `: ${subject(e)}`}
                  </p>
                  <p className="break-words text-sm text-ink-soft">
                    {showTime(e.at)}, {e.email}
                  </p>
                </>
              )}
            />
            <ShowMore query={log} label="Show older changes" />
          </>
        )}
      </Sheet>
    </Page>
  )
}

function Detail({ entry, onClose }: { entry: AuditEntry; onClose: () => void }) {
  const rows = changes(entry)
  // A new record has no before, and a deleted one no after.
  const both = entry.before !== null && entry.after !== null
  return (
    <div className="space-y-2 px-4 py-3">
      {entry.outcome === 'unknown' && (
        <p className="text-caution">The server stopped before it could confirm this change. Check the record to see whether it was saved.</p>
      )}
      {rows.length === 0 ? (
        <p className="text-ink-soft">No visible fields changed.</p>
      ) : (
        <table className="w-full max-w-4xl table-fixed">
          <caption className="sr-only">What changed</caption>
          <thead>
            <tr className="text-left text-sm">
              <th className="w-28 py-1 pr-3 font-medium">Field</th>
              {both ? (
                <>
                  <th className="py-1 pr-3 font-medium">Before</th>
                  <th className="py-1 font-medium">After</th>
                </>
              ) : (
                <th className="py-1 font-medium">Value</th>
              )}
            </tr>
          </thead>
          <tbody>
            {rows.map((c) => (
              <tr key={c.label} className="border-t border-rule align-top">
                <td className="py-1 pr-3 text-ink-soft">{c.label}</td>
                {both && <td className="figures break-words py-1 pr-3 [white-space:pre-line]">{c.before}</td>}
                <td className="figures break-words py-1 [white-space:pre-line]">{both ? c.after : c.after || c.before}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="flex gap-4">
        {entry.object_id && entry.after !== null && entry.op.startsWith('transactions.') && (
          <Link to="/transactions/$transactionId" params={{ transactionId: entry.object_id }} className="underline underline-offset-2">
            Open transaction
          </Link>
        )}
        {entry.object_id && entry.after !== null && entry.op.startsWith('accounts.') && (
          <Link to="/accounts/$accountId" params={{ accountId: entry.object_id }} className="underline underline-offset-2">
            Open account
          </Link>
        )}
        <button type="button" onClick={onClose} className="underline underline-offset-2">
          Close
        </button>
      </p>
    </div>
  )
}
