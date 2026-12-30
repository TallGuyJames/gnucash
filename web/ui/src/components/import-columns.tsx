import { DateText } from '@/components/date-text'
import { Money } from '@/components/money'
import { Sheet } from '@/components/page'
import { Notice } from '@/components/states'
import { StaleNotice } from '@/components/stale'
import { Button, Checkbox, Field, Select, Tag } from '@/components/ui'
import { api, isStale, messageOf } from '@/lib/api'
import {
  asOnStatement, COLUMN_ROLES, inColumn, longDate, mappingOf, moneyColumns, roleOf, setRole, type ColumnRole, type DateOrder, type DecimalMark, type ImportDraft, type ImportRow, type Mapping, type Need,
} from '@/lib/bank'
import { fetchImport, useStoreImport } from '@/lib/bank-queries'
import { showTime } from '@/lib/dates'
import { useSaveQueue } from '@/lib/save-queue'
import type { Account } from '@/lib/types'

const ROLE_NAMES: Record<ColumnRole, string> = {
  date: 'Date', description: 'Description', amount: 'Amount', money_in: 'Money in', money_out: 'Money out', memo: 'Note', num: 'Check number',
  category: 'Category', fitid: "Bank's own id",
}
const DATES: [DateOrder, string][] = [
  ['mdy', 'Month, day, year: 12/31/2026'],
  ['dmy', 'Day, month, year: 31/12/2026'],
  ['ymd', 'Year, month, day: 2026-12-31 or 26/12/31'],
]
const NEEDS: Record<Need, string> = {
  date: 'Choose which column has the date.',
  amount: 'Choose which column has the amount, or one for money in and one for money out.',
  date_format: 'These dates can be read more than one way. Choose the date format.',
  decimal: 'These amounts can be read two ways. Choose how they are written.',
}

type Wanted = { mapping?: Mapping; date_format?: DateOrder | null; decimal?: DecimalMark | null }

/** How to read the file. Every choice is tried on the real file straight away, and the result shows below. */
export function ImportColumns({ draft, account, onDone }: { draft: ImportDraft; account: Account | undefined; onDone: () => void }) {
  const { current, store } = useStoreImport(draft.id)
  const queue = useSaveQueue<'options', Wanted>(
    async (batch) => {
      const body = { ...batch.get('options'), version: current()?.version ?? draft.version }
      await store(await api<ImportDraft>('PUT', `/imports/${draft.id}/options`, { body }))
    },
    (older, newer) => ({ ...older, ...newer }),
  )
  const wanted = queue.pending.get('options') ?? {}
  const set = (change: Wanted) => queue.put([['options', change]])

  const { csv, needs } = draft.statement
  const mapping = wanted.mapping ?? (csv ? mappingOf(csv.mapping) : undefined)
  const dateFormat = wanted.date_format === undefined ? draft.options.date_format : wanted.date_format
  const decimal = wanted.decimal === undefined ? draft.options.decimal : wanted.decimal
  const unread = needs.length ? 0 : draft.rows.filter((r) => r.problem).length
  const heads = account ? moneyColumns(account.type) : { debit: 'Money in', credit: 'Money out' }
  const width = Array.from({ length: csv?.width ?? 0 }, (_, i) => i)

  return (
    <div className="space-y-4">
      {mapping && csv && (
        <Sheet>
          <h2 className="px-4 pt-3 text-lg font-semibold">What is in each column?</h2>
          <p className="px-4 pb-2 text-ink-soft">These are the first lines of the file. Leave a column on "Not used" if it does not matter.</p>
          <div className="overflow-x-auto">
            <table className="ledger w-max min-w-full border-collapse">
              <caption className="sr-only">First lines of the file, with a choice for each column</caption>
              <thead>
                <tr>
                  <th className="px-4 text-left text-sm font-medium">Line</th>
                  {width.map((c) => (
                    <th key={c} scope="col" className="min-w-36 px-1.5 py-2 text-left font-normal">
                      <Select
                        aria-label={`Column ${c + 1}${csv.header[c] ? `, ${csv.header[c]}` : ''}`}
                        value={roleOf(mapping, c)}
                        className={roleOf(mapping, c) ? 'font-semibold' : 'text-ink-soft'}
                        onChange={(e) => set({ mapping: setRole(mapping, c, e.target.value as ColumnRole | '') })}
                      >
                        <option value="">Not used</option>
                        {COLUMN_ROLES.map((role) => (
                          <option key={role} value={role}>
                            {ROLE_NAMES[role]}
                          </option>
                        ))}
                      </Select>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {csv.preview.slice(0, Math.max(6, mapping.skip + 3)).map((line, i) => (
                  <tr key={i} className={i < mapping.skip ? 'border-t border-rule text-ink-soft' : 'border-t border-rule'}>
                    <td className="figures px-4 py-1">{i + 1}</td>
                    {width.map((c) => (
                      <td key={c} className={`max-w-60 truncate px-3 py-1 ${i < mapping.skip ? 'italic' : roleOf(mapping, c) ? '' : 'text-ink-soft'}`} title={line[c]}>
                        {line[c]}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Sheet>
      )}

      <Sheet className="grid gap-4 px-4 py-4 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Date format" error={needs.includes('date_format') && !dateFormat ? 'Choose one. These dates can be read more than one way.' : undefined}>
          <Select value={dateFormat ?? ''} onChange={(e) => set({ date_format: (e.target.value || null) as DateOrder | null })}>
            <option value="">{needs.includes('date_format') ? 'Choose' : 'Worked out from the file'}</option>
            {DATES.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Amounts are written" error={needs.includes('decimal') && !decimal ? 'Choose one. These amounts can be read two ways.' : undefined}>
          <Select value={decimal ?? ''} onChange={(e) => set({ decimal: (e.target.value || null) as DecimalMark | null })}>
            <option value="">{needs.includes('decimal') ? 'Choose' : 'Worked out from the file'}</option>
            <option value=".">1,234.50</option>
            <option value=",">1.234,50</option>
          </Select>
        </Field>
        {mapping && csv && (
          <>
            <Field label="Transactions start on line">
              <Select value={`${mapping.skip}`} onChange={(e) => set({ mapping: { ...mapping, skip: parseInt(e.target.value, 10) } })}>
                {[...new Set([...csv.preview.keys(), mapping.skip])].map((skip) => (
                  <option key={skip} value={`${skip}`}>
                    {skip + 1}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Columns are separated by">
              <Select value={mapping.delimiter} onChange={(e) => set({ mapping: { skip: mapping.skip, delimiter: e.target.value as Mapping['delimiter'] } })}>
                <option value=",">Comma</option>
                <option value=";">Semicolon</option>
                <option value={'\t'}>Tab</option>
                <option value="|">Bar</option>
              </Select>
            </Field>
            <Checkbox
              className="sm:col-span-2 lg:col-span-4"
              label={`Switch the signs: swap ${heads.debit.toLowerCase()} and ${heads.credit.toLowerCase()}`}
              hint="Some card statements show purchases without a minus sign. Tick this if the amounts below are in the wrong column."
              checked={mapping.negate ?? false}
              onChange={(e) => set({ mapping: { ...mapping, negate: e.target.checked } })}
            />
          </>
        )}
      </Sheet>

      {queue.error !== null &&
        (isStale(queue.error) ? (
          <StaleNotice
            load={() => fetchImport(draft.id)}
            show={(theirs) => `Changed by ${theirs.updated_by}, ${showTime(theirs.updated_at)}.`}
            onUseTheirs={(theirs) => void store(theirs).then(queue.drop)}
            onKeepMine={(theirs) => void store(theirs).then(queue.retry)}
          />
        ) : (
          <Notice tone="danger" actions={<Button size="sm" onClick={queue.retry}>Try again</Button>}>{messageOf(queue.error)}</Notice>
        ))}

      <Sheet>
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 px-4 pt-3" aria-live="polite">
          <h2 className="text-lg font-semibold">How it reads</h2>
          <p className="text-ink-soft">
            {queue.busy ? 'Reading the file' : needs.length ? '' : `${draft.rows.length.toLocaleString()} transactions${unread ? `, ${unread.toLocaleString()} that cannot be read` : ''}`}
          </p>
        </div>
        {needs.length ? (
          <ul className="space-y-1 px-4 pb-4 pt-2 font-medium text-caution">
            {needs.map((need) => (
              <li key={need}>{NEEDS[need]}</li>
            ))}
          </ul>
        ) : (
          <div className="overflow-x-auto pt-1">
            <table className="ledger w-full border-collapse">
              <caption className="sr-only">The first transactions as they will be imported</caption>
              <thead>
                <tr className="border-b border-rule-strong text-left text-sm">
                  <th className="py-1.5 pl-4 pr-2 font-semibold">Date</th>
                  <th className="px-2 py-1.5 font-semibold">Description</th>
                  <th className="px-2 py-1.5 text-right font-semibold">{heads.debit}</th>
                  <th className="py-1.5 pl-2 pr-4 text-right font-semibold">{heads.credit}</th>
                </tr>
              </thead>
              <tbody>
                {draft.rows.slice(0, 6).map((r) => (
                  <tr key={r.row} className="border-t border-rule align-top">
                    <td className="whitespace-nowrap py-1.5 pl-4 pr-2">{r.date ? longDate(r.date) : <Tag tone="caution">Not a date</Tag>}</td>
                    <td className="break-words px-2 py-1.5">{r.description}</td>
                    <td className="px-2 py-1.5 text-right">{r.amount === null ? <Tag tone="caution">Not an amount</Tag> : <Money value={inColumn(r.amount, 'debit')} />}</td>
                    <td className="py-1.5 pl-2 pr-4 text-right"><Money value={inColumn(r.amount, 'credit')} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Sheet>

      <div className="flex flex-wrap items-center gap-3 px-4 md:px-0">
        <Button variant="primary" disabled={needs.length > 0 || !account || !queue.idle} onClick={onDone}>
          Continue to the transactions
        </Button>
        {!account && !needs.length && <p className="text-caution">Choose the account at the top first.</p>}
      </div>
    </div>
  )
}

/** The entry in the book that a row looks like, in words. */
export function MatchNote({ row, account }: { row: ImportRow; account: Account }) {
  const match = row.match
  if (!match) return null
  const what = match.other_id ? 'Same amount, under another bank id' : {
    imported: 'Already imported', changed: 'Imported before with another amount or date', same: 'Already in the book', near: 'Same amount, on or near the same day',
  }[match.kind]
  return (
    <span className="block text-sm text-ink-soft">
      {what}: <DateText date={match.date} /> {match.description || 'No description'}
      {match.amount !== undefined && match.amount !== row.amount && (
        <>
          , <Money value={asOnStatement(match.amount, account)} currency={account.currency} /> in the book
        </>
      )}
    </span>
  )
}
