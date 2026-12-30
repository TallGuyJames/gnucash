import { useQueryClient } from '@tanstack/react-query'
import { memo, useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'

import { forDisplay } from '@/lib/accounts'
import { api, isStale, messageOf } from '@/lib/api'
import { cellKey, gridRows, periodName, readEdits, savedAmounts, type Budget } from '@/lib/budgets'
import { cn } from '@/lib/cn'
import { useIsPhone, useUnsavedWarning } from '@/lib/hooks'
import { add, currencyPlaces, format, parseInput, sign, withPlaces } from '@/lib/money'
import { useAccounts, useWrite } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import { Money } from './money'
import { RowMenu } from './row-menu'
import { StaleNotice } from './stale'
import { Empty, Notice } from './states'
import { toast } from './toast'
import { Button, Input, Select } from './ui'

const NONE: ReadonlyMap<string, string> = new Map()

// Once the grid is scrolled, amounts fade out beside the account names. Cut off sharply, 2,150.00 would read as 150.00.
const FADE =
  "after:pointer-events-none after:absolute after:inset-y-0 after:left-full after:w-14 after:bg-gradient-to-r after:from-50% after:to-transparent after:opacity-0 after:content-[''] group-data-[scrolled]:after:opacity-100"

/** Type the budget, one account per row and one period per column. On a phone, one period at a time. */
export function BudgetGrid({ budget, onDirty }: { budget: Budget; onDirty: (dirty: boolean) => void }) {
  const { list, byId } = useAccounts()
  const canEdit = useCan('editor')
  const isPhone = useIsPhone()
  const client = useQueryClient()
  const table = useRef<HTMLTableElement>(null)
  const [edits, setEdits] = useState(NONE)
  // The version the typing started from. Moves on only when somebody resolves a clash.
  const [version, setVersion] = useState(budget.version)
  const [stale, setStale] = useState(false)
  const [period, setPeriod] = useState(0)

  const rows = useMemo(() => gridRows(list, budget), [list, budget])
  const saved = useMemo(() => savedAmounts(budget), [budget])
  const { changes, wrong } = useMemo(() => readEdits(edits, saved, byId), [edits, saved, byId])
  const dirty = changes.length > 0 || wrong.size > 0
  useUnsavedWarning(dirty)
  useEffect(() => onDirty(dirty), [dirty, onDirty])
  useEffect(() => {
    if (!dirty) setVersion(budget.version)
  }, [budget.version, dirty])

  const moveTo = (now: Budget) => {
    client.setQueryData(['budget', now.id], now)
    setVersion(now.version)
  }

  const save = useWrite((_sent: typeof edits) => api<Budget>('PUT', `/budgets/${budget.id}/amounts`, { body: { version, amounts: changes } }), {
    onSuccess: (now, sent) => {
      // Keep what was typed while the save was on its way.
      setEdits((before) => new Map([...before].filter(([key, text]) => sent.get(key) !== text)))
      moveTo(now)
      toast('Budget saved')
    },
    onError: (error) => isStale(error) && setStale(true),
  })

  const edit = useCallback((key: string, text: string) => setEdits((before) => new Map(before).set(key, text)), [])

  const textOf = (id: string, at: number): string => {
    const typed = edits.get(cellKey(id, at))
    if (typed !== undefined) return typed
    const amount = saved.get(cellKey(id, at)) ?? null
    const account = byId.get(id)
    return amount === null || !account ? '' : tidy(forDisplay(amount, account.type), account.currency)
  }

  const fillRow = (id: string, text: string) =>
    setEdits((before) => {
      const next = new Map(before)
      for (let at = 0; at < budget.periods; at++) next.set(cellKey(id, at), text)
      return next
    })

  /** Up, down and Enter move between accounts. Tab and Shift+Tab move between periods. */
  const onKeyDown = (e: KeyboardEvent) => {
    const step = e.key === 'ArrowUp' || (e.key === 'Enter' && e.shiftKey) ? -1 : e.key === 'ArrowDown' || e.key === 'Enter' ? 1 : 0
    const at = (e.target as HTMLElement).dataset.period
    if (!step || at === undefined) return
    e.preventDefault()
    const column = [...(table.current?.querySelectorAll<HTMLInputElement>(`input[data-period="${at}"]`) ?? [])]
    const next = column[column.indexOf(e.target as HTMLInputElement) + step]
    next?.focus()
    next?.select()
  }

  if (!rows.length) {
    return <Empty title="No income or expense accounts yet">Add them under Accounts, then come back to set amounts.</Empty>
  }

  const columns = isPhone ? [Math.min(period, budget.periods - 1)] : budget.period_dates.map((_, i) => i)
  return (
    <form
      noValidate
      aria-label="Budget amounts"
      onSubmit={(e) => {
        e.preventDefault()
        if (changes.length && !wrong.size) save.mutate(edits)
      }}
    >
      {isPhone && (
        <div className="border-b border-rule px-4 py-3">
          <Select aria-label="Period" value={period} onChange={(e) => setPeriod(e.target.selectedIndex)}>
            {budget.period_dates.map((p, i) => (
              <option key={p.start} value={i}>
                {periodName(p)}
              </option>
            ))}
          </Select>
        </div>
      )}
      <div className="group relative overflow-x-auto" onScroll={(e) => e.currentTarget.toggleAttribute('data-scrolled', e.currentTarget.scrollLeft > 0)}>
        <table ref={table} className="ledger w-full border-separate border-spacing-0" onKeyDown={onKeyDown}>
          <caption className="sr-only">Budget amounts</caption>
          <thead>
            <tr>
              <th scope="col" className={cn('sticky left-0 z-10 border-b border-rule-strong bg-sheet py-2 pl-4 pr-2 text-left text-sm font-semibold', FADE, 'after:from-sheet')}>
                Account
              </th>
              {columns.map((i) => (
                <th key={i} scope="col" className="whitespace-nowrap border-b border-rule-strong py-2 pl-2 pr-[7px] text-right text-sm font-semibold">
                  {periodName(budget.period_dates[i]!)}
                </th>
              ))}
              {!isPhone && <th scope="col" className="border-b border-rule-strong px-2 py-2 text-right text-sm font-semibold">Total</th>}
              {canEdit && (
                <th scope="col" className="border-b border-rule-strong py-2 pr-2">
                  <span className="sr-only">Actions</span>
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {rows.map(({ account, depth }, n) => {
              const texts = budget.period_dates.map((_, i) => textOf(account.id, i))
              const band = n % 2 === 1 ? 'bg-band' : 'bg-sheet'
              return (
                <tr key={account.id} className={band}>
                  <th
                    scope="row"
                    className={cn('sticky left-0 z-10 py-1 pr-3 text-left font-normal', band, FADE, n % 2 === 1 ? 'after:from-band' : 'after:from-sheet')}
                    style={{ paddingLeft: `${1 + depth}rem` }}
                    title={account.full_name}
                  >
                    <span className="block max-w-64 truncate">{account.name}</span>
                  </th>
                  {columns.map((i) => {
                    const key = cellKey(account.id, i)
                    return (
                      <td key={i} className="min-w-20 px-0.5 py-0.5">
                        <Cell
                          id={key}
                          period={i}
                          label={`${account.name}, ${periodName(budget.period_dates[i]!)}`}
                          currency={account.currency}
                          text={texts[i]!}
                          wrong={wrong.has(key)}
                          onEdit={edit}
                          disabled={!canEdit}
                        />
                      </td>
                    )
                  })}
                  {!isPhone && (
                    <td className="px-2 py-1 text-right">
                      {texts.some((t) => t.trim()) && (
                        <Money value={add('0', ...texts.map((t) => (t.trim() && parseInput(t)) || '0'))} currency={account.currency} />
                      )}
                    </td>
                  )}
                  {canEdit && (
                    <td className="py-1 pr-2">
                      <RowMenu
                        label={`Actions for ${account.name}`}
                        actions={[
                          texts[columns[0]!]!.trim()
                            ? { label: `Copy ${display(texts[columns[0]!]!, account.currency)} to every period`, run: () => fillRow(account.id, texts[columns[0]!]!) }
                            : null,
                          { label: 'Clear this row', run: () => fillRow(account.id, '') },
                        ]}
                      />
                    </td>
                  )}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <div className="space-y-3 border-t border-rule px-4 py-3">
        <p className="max-w-prose text-sm text-ink-soft">
          Enter income and expenses as positive amounts. An amount on a group is used in place of the amounts inside it.
          {!isPhone && canEdit && ' Enter and the arrow keys move up and down, and Tab moves across.'}
        </p>
        {wrong.size > 0 && <Notice tone="danger">Enter amounts such as 1,250.00 in the marked boxes.</Notice>}
        {save.error && !isStale(save.error) && <Notice tone="danger">{messageOf(save.error)}</Notice>}
        {stale && (
          <StaleNotice
            load={() => api<Budget>('GET', `/budgets/${budget.id}`)}
            show={(theirs) => <p>{theirs.name} has other amounts now. If you keep what you typed, only the boxes you changed are replaced.</p>}
            onUseTheirs={(theirs) => (setEdits(NONE), moveTo(theirs), setStale(false))}
            onKeepMine={(theirs) => (moveTo(theirs), setStale(false))}
          />
        )}
        {canEdit && (
          <div className="flex gap-2">
            <Button type="submit" variant="primary" busy={save.isPending} disabled={!changes.length || wrong.size > 0 || stale}>
              Save amounts
            </Button>
            {dirty && !stale && <Button onClick={() => setEdits(NONE)}>Discard changes</Button>}
          </div>
        )}
      </div>
    </form>
  )
}

/** "1,250.00" while nobody is typing in the box. A negative keeps the plain minus sign that people type. */
function tidy(text: string, currency: string): string {
  const read = parseInput(text)
  const exact = read === null ? null : withPlaces(read, currencyPlaces(currency))
  return exact === null ? text : sign(exact) < 0 ? exact : format(exact, currency)
}

const display = (text: string, currency: string): string => {
  const read = parseInput(text)
  return read === null ? 'this' : format(read, currency)
}

type CellProps = {
  id: string
  period: number
  label: string
  currency: string
  text: string
  wrong: boolean
  disabled: boolean
  onEdit: (key: string, text: string) => void
}

/** Kept apart so that typing in one box does not redraw all of them. */
const Cell = memo(function Cell({ id, period, label, currency, text, wrong, disabled, onEdit }: CellProps) {
  return (
    <Input
      inputMode="decimal"
      className="figures border-transparent px-1 text-right bg-transparent hover:border-rule-strong focus:border-rule-strong focus:bg-field"
      // Never cut off a long amount. The table scrolls sideways instead.
      style={{ minWidth: `calc(${text.length}ch + 12px)` }}
      aria-label={label}
      aria-invalid={wrong || undefined}
      data-period={period}
      disabled={disabled}
      value={text}
      onChange={(e) => onEdit(id, e.target.value)}
      onBlur={() => tidy(text, currency) !== text && onEdit(id, tidy(text, currency))}
      onFocus={(e) => e.target.select()}
    />
  )
})
