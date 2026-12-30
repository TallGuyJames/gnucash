import { Link } from '@tanstack/react-router'
import type { ReactNode } from 'react'

import { showDate } from '@/lib/dates'
import { add, sign } from '@/lib/money'
import { useMe } from '@/lib/queries'
import type { Split, Transaction } from '@/lib/types'
import { DataTable } from './data-table'
import { Money } from './money'
import { Tag } from './ui'

const side = (t: Transaction, want: 1 | -1): string => {
  const names = [...new Set(t.splits.filter((s: Split) => sign(s.value) === want).map((s) => s.account_name))]
  return names.length > 1 ? `${names.length} accounts` : (names[0] ?? '')
}

const size = (t: Transaction): string | null => {
  const debits = t.splits.map((s) => s.value).filter((v) => sign(v) > 0)
  return debits.some((v) => v.includes('/')) ? null : add('0', ...debits)
}

/** Transactions from anywhere in the book: search results and recent activity. */
export function TransactionTable({
  label,
  rows,
  onOpen,
  expanded,
}: {
  label: string
  rows: Transaction[]
  /** Open in place. Without it, the description links to the transaction. */
  onOpen?: (t: Transaction) => void
  expanded?: (t: Transaction) => ReactNode
}) {
  const main = useMe().data?.currency ?? undefined
  const description = (t: Transaction) => {
    const text = t.description || 'No description'
    return (
      <>
        {onOpen ? (
          <button type="button" className="text-left underline-offset-2 hover:underline" onClick={() => onOpen(t)}>
            {text}
          </button>
        ) : (
          <Link to="/transactions/$transactionId" params={{ transactionId: t.id }} className="underline-offset-2 hover:underline">
            {text}
          </Link>
        )}
        {t.void && (
          <span className="ml-2">
            <Tag tone="caution">Void</Tag>
          </span>
        )}
      </>
    )
  }
  const amount = (t: Transaction) => <Money value={size(t)} currency={t.currency} showCurrency={main !== undefined && t.currency !== main} />

  return (
    <DataTable
      label={label}
      rows={rows}
      rowKey={(t) => t.id}
      onRowClick={onOpen}
      expanded={expanded}
      columns={[
        { key: 'date', header: 'Date', className: 'whitespace-nowrap', cell: (t) => <span className="figures">{showDate(t.date)}</span> },
        { key: 'description', header: 'Description', className: 'w-[36%]', cell: description },
        { key: 'from', header: 'From', className: 'w-[24%]', cell: (t) => side(t, -1) },
        { key: 'to', header: 'To', className: 'w-[24%]', cell: (t) => side(t, 1) },
        { key: 'amount', header: 'Amount', align: 'right', cell: amount },
      ]}
      phone={(t) => (
        <div className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-3">
          <span className="min-w-0">{description(t)}</span>
          <span className="text-right font-medium">{amount(t)}</span>
          <span className="col-span-2 truncate text-sm text-ink-soft">
            <span className="figures">{showDate(t.date)}</span> {side(t, 1)}
          </span>
        </div>
      )}
    />
  )
}
