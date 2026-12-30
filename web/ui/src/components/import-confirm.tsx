import { useBlocker } from '@tanstack/react-router'
import { useEffect, useState } from 'react'

import { Modal } from '@/components/dialog'
import { DateText } from '@/components/date-text'
import { Money, NamedMoney } from '@/components/money'
import { Notice } from '@/components/states'
import { Button } from '@/components/ui'
import { api, ApiError, messageOf } from '@/lib/api'
import { addedAnyway, asOnStatement, count, moneyColumns, summarize, type ImportDraft } from '@/lib/bank'
import { fetchImport, useStoreImport } from '@/lib/bank-queries'
import { negate } from '@/lib/money'
import { useAccounts, useSettings, useWrite } from '@/lib/queries'
import type { Account } from '@/lib/types'

/** Measured: about 400 transactions a second for a full file, and a moment for a small one. */
const expected = (rows: number) => Math.max(1, Math.ceil(rows / 400))

export type Confirm = ReturnType<typeof useConfirmImport>

/** Adds the rows. The server does it once, however often it is asked, so asking again is always safe. */
export function useConfirmImport(draft: ImportDraft) {
  const { store } = useStoreImport(draft.id)
  const write = useWrite(() => api<ImportDraft>('POST', `/imports/${draft.id}/confirm`, { body: { version: draft.version } }), {
    onSuccess: store,
    // The rows may be different now, or already in the book. Show how things stand.
    onError: () => fetchImport(draft.id).then(store, () => undefined),
  })
  const run = () => write.mutate(undefined)
  useBlocker({
    shouldBlockFn: () => write.isPending && !window.confirm('The transactions are still being added. If you leave, that carries on without you. Leave?'),
    enableBeforeUnload: write.isPending,
    disabled: !write.isPending,
  })
  return { run, busy: write.isPending, error: write.error, reset: write.reset }
}

/** After a lost answer the server looks in the book and says what happened. Its words go on screen as they are. */
export const confirmProblem = (error: Error): string =>
  error instanceof ApiError && error.unconfirmed && !error.explained
    ? 'The answer did not arrive, so it is not known yet whether the rows were added. Press the button again. Nothing is added twice.'
    : messageOf(error)

/** The rows a refused confirm is about. The server names the first; a closed period stops every row up to that day. */
function rowsConcerned(error: Error, draft: ImportDraft, closed: string | null | undefined) {
  const at = error instanceof ApiError && /^rows\.(\d+)/.exec(error.field ?? '')
  const first = at && draft.rows.find((r) => r.row === +at[1]!)
  if (!first) return []
  const shut = (date: string | null) => Boolean(closed && date && date <= closed)
  return shut(first.date) ? draft.rows.filter((r) => (r.action === 'add' || r.action === 'match') && shut(r.date)) : [first]
}

const NAMED = 5

/** What the server said, and the rows it is about. */
export function ConfirmProblem({ error, draft }: { error: Error; draft: ImportDraft }) {
  const { byId } = useAccounts()
  const account = draft.account_id ? byId.get(draft.account_id) : undefined
  const rows = rowsConcerned(error, draft, useSettings().data?.closed_through)
  return (
    <>
      {confirmProblem(error)}
      {rows.length > 0 && (
        <ul aria-label="Rows this is about" className="pt-1">
          {rows.slice(0, NAMED).map((r) => (
            <li key={r.row}>
              {r.date && <DateText date={r.date} />} {r.description} {r.amount && account && <Money value={asOnStatement(r.amount, account)} currency={account.currency} className="text-inherit" />}
            </li>
          ))}
          {rows.length > NAMED && <li>and {count(rows.length - NAMED, 'more row')}</li>}
        </ul>
      )}
    </>
  )
}

export function Working({ rows }: { rows: number }) {
  const [seconds, setSeconds] = useState(0)
  useEffect(() => {
    const timer = setInterval(() => setSeconds((s) => s + 1), 1000)
    return () => clearInterval(timer)
  }, [])
  const total = expected(rows)
  return (
    <div className="space-y-1.5">
      <p role="status" className="font-medium">
        Adding {count(rows, 'transaction')}. Keep this page open.
      </p>
      {/* The server does it in one step and cannot say how far it is, so this follows the usual time and never claims to be done. */}
      <progress
        className="h-2 w-full appearance-none overflow-hidden rounded [&::-moz-progress-bar]:bg-accent [&::-webkit-progress-bar]:bg-rule [&::-webkit-progress-value]:bg-accent"
        aria-label="Adding transactions"
        max={100}
        value={Math.min(95, Math.round((seconds / total) * 100))}
      />
      <p className="text-sm text-ink-soft">
        <span className="figures">{seconds}</span> seconds. {rows >= 400 ? `Usually about ${total} seconds.` : ''}
      </p>
    </div>
  )
}

/** Last look: exactly what will be added, and nothing is until the button is pressed. */
export function ImportConfirm({ draft, account, confirm, onClose }: { draft: ImportDraft; account: Account; confirm: Confirm; onClose: () => void }) {
  const { byId } = useAccounts()
  const heads = moneyColumns(account.type)
  const s = summarize(draft.rows)
  const again = addedAnyway(draft.rows)
  // Someone else may add the same rows while this is open. The refused confirm then hands them back as open choices.
  const undecided = draft.rows.filter((r) => r.action === 'review').length
  const { ending_balance, ending_date } = draft.statement
  const action = s.add ? `Add ${count(s.add, 'transaction')}` : s.match ? `Mark ${count(s.match, 'transaction')}` : 'Finish without adding'

  return (
    <Modal open onClose={() => !confirm.busy && onClose()} wide title={`Import into ${account.name}?`}>
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-2">
        <ul className="space-y-1">
          <li>
            <strong className="font-semibold">{count(s.add, 'transaction')}</strong> will be added.
          </li>
          {s.match > 0 && <li>{count(s.match, 'transaction')} already in the book will be marked as cleared.</li>}
          {s.skip > 0 && <li>{count(s.skip, 'row')} will be skipped.</li>}
          {undecided > 0 && <li>{count(undecided, 'row')} {undecided === 1 ? 'needs' : 'need'} a choice before this can be imported.</li>}
        </ul>
        {again > 0 && (
          <Notice tone="danger">
            {count(again, 'transaction')} to be added {again === 1 ? 'looks' : 'look'} like {again === 1 ? 'one' : 'ones'} already in the book. If {again === 1 ? 'it is' : 'they are'} the same, go back and skip {again === 1 ? 'it' : 'them'}, or the book will have {again === 1 ? 'it' : 'them'} twice.
          </Notice>
        )}
        {s.add > 0 && (
          <table className="ledger w-full">
            <caption className="sr-only">What will be added, by account</caption>
            <thead>
              <tr className="border-b border-rule-strong text-left text-sm">
                <th className="py-1 pr-3 font-semibold">Account</th>
                <th className="py-1 pr-3 text-right font-semibold">Transactions</th>
                <th className="py-1 text-right font-semibold">Total</th>
              </tr>
            </thead>
            <tbody>
              {s.accounts.map((a) => {
                const other = byId.get(a.id)
                return (
                  <tr key={a.id} className="border-t border-rule">
                    <td className="break-words py-1 pr-3">{other?.full_name}</td>
                    <td className="figures py-1 pr-3 text-right">{a.count.toLocaleString()}</td>
                    {/* The other side of each row, as that account will show it. */}
                    <td className="py-1 text-right">{other && <Money value={asOnStatement(negate(a.amount), other)} currency={account.currency} />}</td>
                  </tr>
                )
              })}
            </tbody>
            <tfoot>
              {([['debit', s.debit], ['credit', s.credit]] as const).map(([side, total], i) => (
                <tr key={side} className={i ? '' : 'subtotal'}>
                  <td colSpan={2} className="py-1 pr-3">
                    {heads[side]}, {account.name}
                  </td>
                  <td className="py-1 text-right font-semibold">
                    <Money value={total} currency={account.currency} />
                  </td>
                </tr>
              ))}
            </tfoot>
          </table>
        )}
        {draft.statement.warnings.map((warning) => (
          <Notice key={warning}>{warning}</Notice>
        ))}
        {ending_balance && (
          <p className="text-ink-soft">
            The bank gives a balance of <NamedMoney value={asOnStatement(ending_balance, account)} currency={account.currency} className="text-ink" />
            {ending_date && <> on <DateText date={ending_date} /></>}. Reconcile afterwards to check it.
          </p>
        )}
        {confirm.error && <Notice tone="danger"><ConfirmProblem error={confirm.error} draft={draft} /></Notice>}
        {confirm.busy && <Working rows={s.add + s.match} />}
      </div>
      <div className="flex flex-row-reverse justify-start gap-2 px-5 pb-4 pt-3">
        {undecided === 0 && (
          <Button variant="primary" busy={confirm.busy} onClick={confirm.run}>
            {action}
          </Button>
        )}
        <Button disabled={confirm.busy} onClick={onClose}>
          Go back
        </Button>
      </div>
    </Modal>
  )
}
