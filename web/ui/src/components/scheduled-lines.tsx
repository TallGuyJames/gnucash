import { X } from 'lucide-react'
import { useCallback } from 'react'

import { canPost } from '@/lib/accounts'
import { cn } from '@/lib/cn'
import { absolute, isZero, sign } from '@/lib/money'
import { absorb, blankLine, imbalance, isBlank, type Line, type Problems } from '@/lib/splits'
import type { Account } from '@/lib/types'
import { AccountPicker } from './account-picker'
import { Money, MoneyInput } from './money'
import { Button, Input } from './ui'

const COLS = 'md:grid-cols-[minmax(12rem,3fr)_minmax(8rem,2fr)_8rem_8rem_2rem]'
const HINT = 'md:placeholder:text-transparent'

/** Keep one empty line at the end, so the next line is always one Tab away. */
export const withSpare = (lines: Line[]): Line[] => (lines.length && isBlank(lines[lines.length - 1]!) ? lines : [...lines, blankLine()])

/** The lines of the transaction a schedule makes: fixed amounts, one currency. */
export function ScheduledLines({ lines, onChange, currency, problems }: { lines: Line[]; onChange: (lines: Line[]) => void; currency: string; problems: Problems }) {
  const allow = useCallback((a: Account) => canPost(a) && a.currency === currency, [currency])
  const left = imbalance(lines)
  const set = (key: string, change: Partial<Line>) => {
    let next = lines.map((l) => (l.key === key ? { ...l, ...change } : l))
    const line = next.find((l) => l.key === key)
    if (change.account_id && line && !line.debit && !line.credit) next = absorb(next, key, currency)
    onChange(withSpare(next))
  }
  return (
    <div role="group" aria-label="Lines" className="ledger">
      <div className={cn('hidden gap-2 pb-1 text-sm font-medium md:grid', COLS)} aria-hidden>
        <span>Account</span>
        <span>Memo</span>
        <span className="text-right">Debit</span>
        <span className="text-right">Credit</span>
      </div>
      <div className="space-y-3 md:space-y-1.5">
        {lines.map((line, i) => {
          const wrong = problems.lines[line.key]
          const n = i + 1
          return (
            <div key={line.key} className="border-t border-rule pt-3 md:border-0 md:pt-0">
              <div className={cn('grid grid-cols-[1fr_1fr_auto] items-center gap-2', COLS)}>
                <AccountPicker
                  className="col-span-2 md:col-span-1"
                  aria-label={`Account, line ${n}`}
                  aria-invalid={wrong?.account ? true : undefined}
                  allow={allow}
                  value={line.account_id}
                  onChange={(account_id) => set(line.key, { account_id })}
                />
                <Input
                  className={cn('col-span-3 md:col-span-1', HINT)}
                  aria-label={`Memo, line ${n}`}
                  placeholder="Memo"
                  value={line.memo}
                  onChange={(e) => set(line.key, { memo: e.target.value })}
                />
                <MoneyInput
                  className={HINT}
                  aria-label={`Debit, line ${n}`}
                  placeholder="Debit"
                  aria-invalid={wrong?.value ? true : undefined}
                  currency={currency}
                  value={line.debit}
                  onChange={(debit) => set(line.key, debit ? { debit, credit: '' } : { debit })}
                />
                <MoneyInput
                  className={cn('col-span-2 md:col-span-1', HINT)}
                  aria-label={`Credit, line ${n}`}
                  placeholder="Credit"
                  aria-invalid={wrong?.value ? true : undefined}
                  currency={currency}
                  value={line.credit}
                  onChange={(credit) => set(line.key, credit ? { credit, debit: '' } : { credit })}
                />
                {!isBlank(line) && (
                  <Button
                    variant="quiet"
                    size="icon"
                    className="col-start-3 row-start-1 justify-self-end md:col-start-auto md:row-start-auto"
                    aria-label={`Remove line ${n}`}
                    onClick={() => onChange(withSpare(lines.filter((l) => l.key !== line.key)))}
                  >
                    <X />
                  </Button>
                )}
              </div>
              {wrong && <p className="pt-1 text-sm text-negative">{[wrong.account, wrong.value].filter(Boolean).join(' ')}</p>}
            </div>
          )
        })}
      </div>
      <p role="status" className={cn('mt-2 py-1 font-medium', isZero(left) ? 'text-ink-soft' : 'text-negative')}>
        {isZero(left) ? (
          'In balance'
        ) : (
          <>
            Out of balance by <Money value={absolute(left)} currency={currency} /> {currency}. Add {sign(left) > 0 ? 'credits' : 'debits'}.
          </>
        )}
      </p>
    </div>
  )
}
