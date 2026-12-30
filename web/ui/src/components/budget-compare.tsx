import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { api } from '@/lib/api'
import { currentPeriod, periodName, shown, shownTotal, type BudgetReport, type Cell, type ReportRow } from '@/lib/budgets'
import { today } from '@/lib/dates'
import { DataTable } from './data-table'
import { Money } from './money'
import { Empty, QueryState } from './states'
import { Select } from './ui'

/** What happened next to what was planned, for one period or for all of it. */
export function BudgetCompare({ id }: { id: string }) {
  const query = useQuery({ queryKey: ['budget-report', id], queryFn: () => api<BudgetReport>('GET', `/budgets/${id}/report`) })
  return <QueryState query={query}>{(report) => <Report report={report} />}</QueryState>
}

type Row = { key: string; name: string; depth: number; currency: string; cell: Cell; total: boolean }

function Report({ report }: { report: BudgetReport }) {
  const [period, setPeriod] = useState(() => `${currentPeriod(report.period_dates, today()) ?? 'all'}`)
  if (!report.items.length) return <Empty title="Nothing to compare yet">Set some amounts first, or wait until something is posted in this time.</Empty>

  const pick = (row: { periods: Cell[]; total: Cell }) => (period === 'all' ? row.total : row.periods[+period]!)
  const depths = new Map<string, number>()
  const rows: Row[] = report.items.map((item: ReportRow) => {
    const depth = item.parent_id && depths.has(item.parent_id) ? depths.get(item.parent_id)! + 1 : 0
    depths.set(item.account_id, depth)
    return { key: item.account_id, name: item.name, depth, currency: item.currency, cell: shown(pick(item), item.type), total: false }
  })
  const several = report.totals.length > 1
  for (const t of report.totals) {
    rows.push({ key: t.currency, name: `Income less expenses${several ? `, ${t.currency}` : ''}`, depth: 0, currency: t.currency, cell: shownTotal(pick(t)), total: true })
  }

  const money = (row: Row, value: string | null) =>
    value === null ? <span className="text-ink-soft">None</span> : (
      <Money value={value} currency={row.currency} showCurrency={several && !row.total} className={row.total ? 'font-semibold' : undefined} />
    )
  return (
    <>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-rule px-4 py-3">
        <Select className="w-44" aria-label="Period" value={period} onChange={(e) => setPeriod(e.target.value)}>
          <option value="all">Whole budget</option>
          {report.period_dates.map((p, i) => (
            <option key={p.start} value={i}>
              {periodName(p)}
            </option>
          ))}
        </Select>
        <p className="max-w-prose text-sm text-ink-soft">
          For income and expenses, a negative difference means less income or more spending than planned. A group includes the accounts inside it.
        </p>
      </div>
      <DataTable
        label="Actual against budget"
        rows={rows}
        rowKey={(r) => r.key}
        rowClassName={(r) => (r.total ? 'font-semibold' : undefined)}
        columns={[
          { key: 'name', header: 'Account', className: 'w-1/2', cell: (r) => <span style={{ paddingLeft: `${r.depth}rem` }}>{r.name}</span> },
          { key: 'budget', header: 'Budget', align: 'right', cell: (r) => money(r, r.cell.budget) },
          { key: 'actual', header: 'Actual', align: 'right', cell: (r) => money(r, r.cell.actual) },
          { key: 'difference', header: 'Difference', align: 'right', cell: (r) => r.cell.difference !== null && money(r, r.cell.difference) },
        ]}
        phone={(r) => (
          <div>
            <p style={{ paddingLeft: `${r.depth * 0.75}rem` }}>{r.name}</p>
            <dl className="grid grid-cols-3 gap-2 text-right">
              {([['Budget', r.cell.budget], ['Actual', r.cell.actual], ['Difference', r.cell.difference]] as const).map(([label, value]) => (
                <div key={label}>
                  <dt className="text-xs text-ink-soft">{label}</dt>
                  <dd>{label === 'Difference' && value === null ? null : money(r, value)}</dd>
                </div>
              ))}
            </dl>
          </div>
        )}
      />
    </>
  )
}
