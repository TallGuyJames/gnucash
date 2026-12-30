import { Fragment, type ReactNode } from 'react'

import { cn } from '@/lib/cn'
import { useIsPhone } from '@/lib/hooks'

export type Column<T> = {
  key: string
  header: ReactNode
  cell: (row: T) => ReactNode
  /** Use 'right' for every amount. */
  align?: 'left' | 'right'
  className?: string
}

type Props<T> = {
  /** Read by screen readers. Say what the table holds. */
  label: string
  columns: Column<T>[]
  rows: T[]
  rowKey: (row: T) => string
  /** How one row looks on a phone, where columns do not fit. */
  phone: (row: T) => ReactNode
  /** Extra row shown first, such as an entry form. Gets the column count. */
  entry?: ReactNode
  /** Content shown under a row, such as an editor. Return null for closed rows. */
  expanded?: (row: T) => ReactNode
  /** Mouse shortcut only: also give the row a real button or link for the keyboard. */
  onRowClick?: (row: T) => void
  rowClassName?: (row: T) => string | undefined
  footer?: ReactNode
}

/** Banded rows, sticky headings, amounts to the right. On a phone each row becomes a block. */
export function DataTable<T>({ label, columns, rows, rowKey, phone, entry, expanded, onRowClick, rowClassName, footer }: Props<T>) {
  const isPhone = useIsPhone()

  if (isPhone) {
    return (
      <ul aria-label={label} className="ledger">
        {rows.map((row, i) => {
          const more = expanded?.(row)
          return (
            <li key={rowKey(row)} className={cn('border-b border-rule', i % 2 === 1 && 'bg-band', rowClassName?.(row))}>
              {more ?? (
                <div className="px-4 py-2.5" onClick={onRowClick && (() => onRowClick(row))}>
                  {phone(row)}
                </div>
              )}
            </li>
          )
        })}
      </ul>
    )
  }

  return (
    <table className="ledger w-full border-collapse">
      <caption className="sr-only">{label}</caption>
      <thead>
        <tr>
          {columns.map((c) => (
            <th
              key={c.key}
              scope="col"
              className={cn(
                'sticky top-0 z-10 whitespace-nowrap border-b border-rule-strong bg-sheet px-2 py-2 text-left text-sm font-semibold first:pl-4 last:pr-4',
                c.align === 'right' && 'text-right',
                c.className,
              )}
            >
              {c.header}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {entry}
        {rows.map((row, i) => {
          const more = expanded?.(row)
          return (
            <Fragment key={rowKey(row)}>
              <tr
                className={cn('group/row border-b border-rule/70', i % 2 === 1 && 'bg-band', onRowClick && 'cursor-pointer', more && 'bg-rule/50', rowClassName?.(row))}
                onClick={
                  onRowClick &&
                  ((e) => {
                    if (!(e.target as HTMLElement).closest('a, button, input, select, [role="menu"]')) onRowClick(row)
                  })
                }
              >
                {columns.map((c) => (
                  <td key={c.key} className={cn('px-2 py-1.5 align-baseline first:pl-4 last:pr-4', c.align === 'right' && 'text-right', c.className)}>
                    {c.cell(row)}
                  </td>
                ))}
              </tr>
              {more && (
                <tr className="border-b border-rule-strong">
                  <td colSpan={columns.length} className="p-0">
                    {more}
                  </td>
                </tr>
              )}
            </Fragment>
          )
        })}
      </tbody>
      {footer && <tfoot>{footer}</tfoot>}
    </table>
  )
}
