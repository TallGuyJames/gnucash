import { Check } from 'lucide-react'

import { showDate } from '@/lib/dates'
import { debitCredit } from '@/lib/splits'
import { useAccounts } from '@/lib/queries'
import type { Reconcile, Transaction } from '@/lib/types'
import { Money } from './money'
import { Tag } from './ui'

const STATE: Partial<Record<Reconcile, string>> = { c: 'Cleared', y: 'Reconciled', f: 'Frozen', v: 'Void' }

export function ReconcileMark({ state }: { state: Reconcile }) {
  const label = STATE[state]
  if (!label) return null
  if (state === 'y' || state === 'f') return <Check className="inline size-4 text-ink-soft" aria-label={label} role="img" />
  return (
    <span className="text-sm text-ink-soft" title={label}>
      <span aria-hidden>{state}</span>
      <span className="sr-only">{label}</span>
    </span>
  )
}

/** A transaction that cannot be changed here: for viewers, voided entries and "their version". */
export function TransactionView({ transaction: t }: { transaction: Transaction }) {
  const { byId } = useAccounts()
  return (
    <div className="space-y-2">
      <p className="flex flex-wrap items-baseline gap-x-4">
        <span className="figures">{showDate(t.date)}</span>
        {t.num && <span className="figures">{t.num}</span>}
        <span className="font-medium">{t.description || 'No description'}</span>
        {t.void && <Tag tone="caution">Void: {t.void_reason || 'no reason given'}</Tag>}
      </p>
      <table className="ledger w-full max-w-4xl">
        <caption className="sr-only">Lines of this transaction</caption>
        <thead>
          <tr className="text-left text-sm">
            <th className="py-1 pr-3 font-medium">Account</th>
            <th className="hidden py-1 pr-3 font-medium sm:table-cell">Memo</th>
            <th className="py-1 pr-3 text-right font-medium">Debit</th>
            <th className="py-1 text-right font-medium">Credit</th>
          </tr>
        </thead>
        <tbody>
          {t.splits.map((s) => {
            const { debit, credit } = debitCredit(s.value)
            return (
              <tr key={s.id} className="border-t border-rule align-baseline">
                <td className="py-1 pr-3">
                  {byId.get(s.account_id)?.full_name ?? s.account_name} <ReconcileMark state={s.reconcile} />
                  {s.memo && <span className="block text-sm text-ink-soft sm:hidden">{s.memo}</span>}
                </td>
                <td className="hidden py-1 pr-3 sm:table-cell">{s.memo}</td>
                <td className="py-1 pr-3 text-right">{debit && <Money value={debit} currency={t.currency} />}</td>
                <td className="py-1 text-right">{credit && <Money value={credit} currency={t.currency} />}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
      {t.notes && <p className="whitespace-pre-wrap text-ink-soft">{t.notes}</p>}
    </div>
  )
}
