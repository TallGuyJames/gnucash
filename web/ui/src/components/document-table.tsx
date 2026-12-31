import { documentTitle, signed, type Side } from '@/lib/business'
import type { DocumentSummary } from '@/lib/business-types'
import { DocumentLink, OwnerLink, StatusTag } from './business-links'
import { DataTable, type Column } from './data-table'
import { DateText } from './date-text'
import { NamedMoney } from './money'
import { Tag } from './ui'

/** Invoices, bills or quotes. A credit note counts the other way, so it carries a minus sign. */
export function DocumentTable({ side, rows, label, showOwner = true }: { side: Side; rows: DocumentSummary[]; label: string; showOwner?: boolean }) {
  const quotes = side.document === 'quote'
  const link = (d: DocumentSummary) => (
    <span className="whitespace-nowrap">
      <DocumentLink kind={d.kind} id={d.id}>
        {d.number || 'No number'}
      </DocumentLink>
      {d.credit_note && (
        <span className="ml-2">
          <Tag>Credit note</Tag>
        </span>
      )}
    </span>
  )
  const amount = (d: DocumentSummary, value: string) => <NamedMoney value={signed(d, value)} currency={d.currency} />
  const columns: Column<DocumentSummary>[] = [
    { key: 'date', header: 'Date', cell: (d) => <DateText date={d.date_posted ?? d.date_opened} />, className: 'w-28' },
    { key: 'number', header: 'Number', cell: link, className: 'w-44' },
    ...(showOwner ? [{ key: 'owner', header: side.title, cell: (d: DocumentSummary) => <OwnerLink side={side} id={d.owner_id}>{d.owner_name}</OwnerLink> }] : []),
    { key: 'reference', header: 'Reference', cell: (d) => <span className="text-ink-soft">{d.reference}</span> },
    quotes
      ? { key: 'until', header: 'Valid until', cell: (d) => d.valid_until && <DateText date={d.valid_until} />, className: 'w-28' }
      : { key: 'due', header: 'Due', cell: (d) => d.due_date && !d.credit_note && <DateText date={d.due_date} />, className: 'w-28' },
    { key: 'status', header: 'Status', cell: (d) => <StatusTag document={d} />, className: 'w-32' },
    { key: 'total', header: 'Total', align: 'right', cell: (d) => amount(d, d.total), className: 'w-32' },
    ...(quotes ? [] : [{ key: 'balance', header: 'Left', align: 'right' as const, cell: (d: DocumentSummary) => (d.status === 'draft' ? null : amount(d, d.balance)), className: 'w-32' }]),
  ]
  return (
    <DataTable
      label={label}
      columns={columns}
      rows={rows}
      rowKey={(d) => d.id}
      phone={(d) => (
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0 space-y-0.5">
            <p className="font-medium">
              <DocumentLink kind={d.kind} id={d.id}>
                {documentTitle(d)} {d.number}
              </DocumentLink>
            </p>
            {showOwner && <p className="truncate">{d.owner_name}</p>}
            <p className="text-ink-soft">
              <DateText date={d.date_posted ?? d.date_opened} />
              {d.due_date && !d.credit_note && (
                <>
                  , due <DateText date={d.due_date} />
                </>
              )}
            </p>
          </div>
          <div className="space-y-1 text-right">
            <p>{amount(d, d.status === 'draft' || d.status === 'paid' ? d.total : d.balance)}</p>
            <StatusTag document={d} />
          </div>
        </div>
      )}
    />
  )
}
