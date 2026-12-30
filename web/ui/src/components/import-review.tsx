import { useCallback, useState } from 'react'

import { AccountPicker } from '@/components/account-picker'
import { DataTable } from '@/components/data-table'
import { DateText } from '@/components/date-text'
import { Money } from '@/components/money'
import { Sheet } from '@/components/page'
import { StaleNotice } from '@/components/stale'
import { Empty, Notice } from '@/components/states'
import { toast } from '@/components/toast'
import { Button, Input, Select, Tag } from '@/components/ui'
import { canPost } from '@/lib/accounts'
import { api, isStale, messageOf } from '@/lib/api'
import { alike, asOnStatement, count, inColumn, inFilter, moneyColumns, needsChoice, type Filter, type ImportDraft, type ImportRow, type RowChange } from '@/lib/bank'
import { fetchImport, useStoreImport } from '@/lib/bank-queries'
import { showTime } from '@/lib/dates'
import { useSaveQueue } from '@/lib/save-queue'
import type { Account } from '@/lib/types'
import { MatchNote } from './import-columns'
import { ImportConfirm, type Confirm } from './import-confirm'

const SHOWN = 100
const FILTERS: [Filter, string][] = [
  ['all', 'All'],
  ['choice', 'Needs a choice'],
  ['add', 'To add'],
  ['match', 'Already in the book'],
  ['skip', 'Skipped'],
]

/** Every row of the statement and what happens to it. Choices are saved as they are made. */
export function ImportReview({ draft, account, confirm }: { draft: ImportDraft; account: Account; confirm: Confirm }) {
  const { current, store } = useStoreImport(draft.id)
  const heads = moneyColumns(account.type)
  // The rows a filter showed when it was chosen, so that a row does not vanish while it is being changed.
  const [filter, setFilter] = useState<{ name: Filter; rows: Set<number> | null }>({ name: 'all', rows: null })
  const [shown, setShown] = useState(SHOWN)
  const [asking, setAsking] = useState(false)
  const [bulk, setBulk] = useState<string | null>(null)

  const queue = useSaveQueue<number, RowChange>(
    async (batch) => {
      const rows = [...batch].map(([row, change]) => ({ row, ...change }))
      await store(await api<ImportDraft>('PATCH', `/imports/${draft.id}`, { body: { version: current()?.version ?? draft.version, rows } }))
    },
    (older, newer) => ({ ...older, ...newer }),
  )
  const pending = queue.pending
  const rows: ImportRow[] = pending.size ? draft.rows.map((r) => (pending.has(r.row) ? { ...r, ...pending.get(r.row) } : r)) : draft.rows
  const open = rows.filter(needsChoice).length
  const unsure = rows.filter((r) => r.action === 'review')
  const missing = rows.filter((r) => r.action === 'add' && !r.account_id)
  const listed = filter.rows ? rows.filter((r) => filter.rows!.has(r.row)) : rows

  const show = (name: Filter) => {
    setFilter({ name, rows: name === 'all' ? null : new Set(rows.filter((r) => inFilter(r, name)).map((r) => r.row)) })
    setShown(SHOWN)
  }
  const change = (row: ImportRow, what: RowChange) => queue.put([[row.row, what]])
  const choose = (row: ImportRow, account_id: string | null) => {
    if (account_id === row.account_id) return
    const others = account_id && !row.account_id ? alike(rows, row) : []
    queue.put([row, ...others].map((r) => [r.row, { account_id }]))
    if (others.length) toast(`Also used for ${count(others.length, 'other row')} with the same description`)
  }
  const allow = useCallback((a: Account) => canPost(a) && a.id !== account.id && a.currency === account.currency, [account.id, account.currency])

  const what = (r: ImportRow) =>
    r.problem ? null : (
      <Select
        aria-label={`What to do with ${r.description}`}
        aria-invalid={r.action === 'review' || undefined}
        value={r.action}
        onChange={(e) => change(r, { action: e.target.value as 'add' | 'match' | 'skip' })}
      >
        {r.action === 'review' && <option value="review">Choose</option>}
        <option value="add">{r.match ? 'Add anyway' : 'Add'}</option>
        {/* The bank's id says so, but the amount or date does not. Matching would hide the difference. */}
        {r.match && r.match.kind !== 'changed' && <option value="match">Same one</option>}
        <option value="skip">Skip</option>
      </Select>
    )
  const where = (r: ImportRow) =>
    r.problem ? (
      <Tag tone="caution">{r.problem}</Tag>
    ) : r.action === 'add' ? (
      <AccountPicker
        aria-label={`Account for ${r.description}`}
        aria-invalid={!r.account_id || undefined}
        placeholder="Choose an account"
        allow={allow}
        value={r.account_id}
        onChange={(id) => choose(r, id)}
      />
    ) : r.match ? null : (
      <span className="text-ink-soft">Not added</span>
    )
  const description = (r: ImportRow) => (
    <>
      {r.action === 'add' && !r.problem ? <Description row={r} onChange={(text) => change(r, { description: text })} /> : <span className={r.action === 'skip' ? 'text-ink-soft' : ''}>{r.description}</span>}
      {r.memo && <span className="block text-sm text-ink-soft">{r.memo}</span>}
      <MatchNote row={r} account={account} />
    </>
  )
  const date = (r: ImportRow) => (r.date ? <DateText date={r.date} /> : null)

  return (
    <div>
      <div className="mb-3 space-y-3">
        {queue.error !== null &&
          (isStale(queue.error) ? (
            <StaleNotice
              load={() => fetchImport(draft.id)}
              show={(theirs) => `Changed by ${theirs.updated_by}, ${showTime(theirs.updated_at)}.`}
              onUseTheirs={(theirs) => void store(theirs).then(queue.drop)}
              onKeepMine={(theirs) => void store(theirs).then(queue.retry)}
            />
          ) : (
            <Notice tone="danger" actions={<Button size="sm" onClick={queue.retry}>Save again</Button>}>
              Your last changes are not saved. {messageOf(queue.error)}
            </Notice>
          ))}
        {unsure.length > 1 && (
          <div className="flex flex-wrap items-center gap-2 px-4 md:px-0">
            <span>{count(unsure.length, 'row')} may already be in the book. Do the same with all of them:</span>
            <Button variant="primary" onClick={() => queue.put(unsure.map((r) => [r.row, { action: 'skip' }]))}>Skip them all</Button>
            <Button onClick={() => queue.put(unsure.map((r) => [r.row, { action: 'add' }]))}>Add them all</Button>
          </div>
        )}
        {missing.length > 1 && (
          <div className="flex flex-wrap items-center gap-2 px-4 md:px-0">
            <span>{count(missing.length, 'row')} to add have no account. Use one for all of them:</span>
            <AccountPicker aria-label="Account for every row without one" className="w-64" value={bulk} onChange={setBulk} allow={allow} />
            <Button disabled={!bulk} onClick={() => (queue.put(missing.map((r) => [r.row, { account_id: bulk }])), setBulk(null))}>
              Use it
            </Button>
          </div>
        )}
        <div role="group" aria-label="Show" className="flex flex-wrap gap-1.5 px-4 md:px-0">
          {FILTERS.map(([name, label]) => {
            const n = rows.filter((r) => inFilter(r, name)).length
            if (!n && name !== 'all' && filter.name !== name) return null
            return (
              <Button key={name} size="sm" aria-pressed={filter.name === name} className={filter.name === name ? 'border-ink bg-ink text-sheet hover:bg-ink' : ''} onClick={() => show(name)}>
                {label} <span className="figures">{n.toLocaleString()}</span>
              </Button>
            )
          })}
        </div>
      </div>

      <Sheet>
        {listed.length ? (
          <DataTable
            label="Rows of the statement"
            rows={listed.slice(0, shown)}
            rowKey={(r) => `${r.row}`}
            rowClassName={(r) => (needsChoice(r) ? 'bg-caution-soft' : undefined)}
            columns={[
              { key: 'date', header: 'Date', className: 'whitespace-nowrap', cell: (r) => <span className="block pt-1.5">{date(r)}</span> },
              { key: 'description', header: 'Description', className: 'w-[36%]', cell: description },
              { key: 'debit', header: heads.debit, align: 'right', className: 'min-w-[6.5rem]', cell: (r) => <Money value={inColumn(r.amount, 'debit')} currency={account.currency} className="block pt-1.5" /> },
              { key: 'credit', header: heads.credit, align: 'right', className: 'min-w-[6.5rem]', cell: (r) => <Money value={inColumn(r.amount, 'credit')} currency={account.currency} className="block pt-1.5" /> },
              { key: 'what', header: 'What to do', className: 'min-w-[10rem]', cell: what },
              { key: 'where', header: 'Account', className: 'w-[28%] min-w-[12rem]', cell: where },
            ]}
            phone={(r) => (
              <div className="space-y-2">
                <div className="flex justify-between gap-3">
                  {date(r)}
                  <Money value={r.amount === null ? null : asOnStatement(r.amount, account)} currency={account.currency} className="font-medium" />
                </div>
                <div>{description(r)}</div>
                <div className="grid grid-cols-[8.5rem_minmax(0,1fr)] items-center gap-2 empty:hidden">
                  {what(r)}
                  {where(r)}
                </div>
              </div>
            )}
          />
        ) : (
          <Empty title="No rows here" />
        )}
        {listed.length > shown && (
          <div className="px-4 py-3">
            <Button onClick={() => setShown(shown + SHOWN)}>Show more ({(listed.length - shown).toLocaleString()} left)</Button>
          </div>
        )}
      </Sheet>

      <div data-bottom-bar className="sticky bottom-0 z-20 flex flex-wrap items-center justify-between gap-x-6 gap-y-2 border-y-2 border-rule-strong bg-sheet px-4 py-2.5 md:border-x">
        <p role="status">
          {open ? (
            <span className="text-caution">{count(open, 'row needs', 'rows need')} a choice before this can be imported.</span>
          ) : rows.some((r) => r.action !== 'skip') ? (
            'Nothing is in the book yet. Check the totals next.'
          ) : (
            'Every row is skipped, so there is nothing to import.'
          )}
        </p>
        {open ? (
          <Button onClick={() => show('choice')}>Show {open === 1 ? 'it' : 'them'}</Button>
        ) : (
          <Button variant="primary" disabled={!queue.idle} onClick={() => (confirm.reset(), setAsking(true))}>
            Check and import
          </Button>
        )}
      </div>
      {asking && <ImportConfirm draft={draft} account={account} confirm={confirm} onClose={() => setAsking(false)} />}
    </div>
  )
}

/** Banks write long, shouted descriptions. Changing one is saved on leaving the field. */
function Description({ row, onChange }: { row: ImportRow; onChange: (text: string) => void }) {
  const [text, setText] = useState<string | null>(null)
  return (
    <Input
      aria-label={`Description, row ${row.row + 1}`}
      title={row.description}
      value={text ?? row.description}
      onChange={(e) => setText(e.target.value)}
      onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
      onBlur={() => {
        const next = text?.trim()
        if (next && next !== row.description) onChange(next)
        setText(null)
      }}
    />
  )
}
