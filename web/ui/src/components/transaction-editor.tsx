import { X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'

import { unitName } from '@/lib/accounts'
import { api, ApiError, isStale, messageOf, useRequestId } from '@/lib/api'
import { cn } from '@/lib/cn'
import { today } from '@/lib/dates'
import { askToLeave, useUnsavedWarning } from '@/lib/hooks'
import { patch } from '@/lib/landed'
import { absolute, add, equal, isZero, parseInput, sign } from '@/lib/money'
import { fetchTransaction, useAccounts, useWrite } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import {
  absorb, blankLine, draftFrom, finish, imbalance, isBlank, lineValue, movesNothing, touchesReconciled, type Draft, type Line, type Problems,
} from '@/lib/splits'
import type { Transaction } from '@/lib/types'
import { AccountPicker } from './account-picker'
import { Attachments } from './attachments'
import { DateInput } from './date-input'
import { ConfirmDialog, FormDialog } from './dialog'
import { Money, MoneyInput } from './money'
import { StaleNotice } from './stale'
import { Notice } from './states'
import { toast } from './toast'
import { TransactionView } from './transaction-view'
import { Button, Field, Input, Textarea } from './ui'

type Props = {
  /** Leave out for a new transaction. */
  transaction?: Transaction
  /** Starting values. Required for a new transaction, because they carry its currency. */
  start?: Draft
  onSaved: (saved: Transaction) => void
  onDeleted?: () => void
  onCancel: () => void
}

export const emptyDraft = (currency: string): Draft => ({
  date: today(),
  num: '',
  description: '',
  notes: '',
  currency,
  lines: [blankLine(), blankLine()],
})

/** Keep one empty line at the end, so the next line is always one Tab away. */
const withSpare = (lines: Line[]): Line[] => (lines.length && isBlank(lines[lines.length - 1]!) ? lines : [...lines, blankLine()])

const needsConfirming = (error: unknown) => error instanceof ApiError && error.field === 'confirm_reconciled'

// The headings say this on a wide screen, so there it would only be noise.
const HINT = 'md:placeholder:text-transparent'

const NO_PROBLEMS: Problems = { lines: {} }
const comparable = (d: Draft) => JSON.stringify({ ...d, lines: d.lines.filter((l) => !isBlank(l)).map(({ key: _key, ...l }) => l) })

/** Any number of lines. Saving stays off until debits and credits are equal. */
export function TransactionEditor(props: Props) {
  const canEdit = useCan('editor')
  if (props.transaction && (!canEdit || props.transaction.void || props.transaction.read_only_reason)) {
    return <LockedTransaction transaction={props.transaction} canEdit={canEdit} onClose={props.onCancel} onSaved={props.onSaved} />
  }
  return <Editor {...props} />
}

function LockedTransaction({
  transaction,
  canEdit,
  onClose,
  onSaved,
}: {
  transaction: Transaction
  canEdit: boolean
  onClose: () => void
  onSaved: (saved: Transaction) => void
}) {
  const undo = useWrite(
    () => api<Transaction>('POST', `/transactions/${transaction.id}/unvoid`, { body: { version: transaction.version } }),
    {
      onSuccess: (saved) => {
        toast('Void undone')
        onSaved(saved)
      },
    },
  )
  return (
    <div className="space-y-3 px-4 py-3">
      {transaction.read_only_reason && !transaction.void && <Notice tone="info">{transaction.read_only_reason}</Notice>}
      <TransactionView transaction={transaction} />
      {undo.error && <Notice tone="danger">{messageOf(undo.error)}</Notice>}
      <div className="flex gap-2">
        {transaction.void && canEdit && (
          <Button busy={undo.isPending} onClick={() => undo.mutate(undefined)}>
            Undo void
          </Button>
        )}
        <Button onClick={onClose}>Close</Button>
      </div>
      <div className="-mx-4 border-t border-rule">
        <Attachments kind="transaction" id={transaction.id} />
      </div>
    </div>
  )
}

function Editor({ transaction, start, onSaved, onDeleted, onCancel }: Props) {
  const { byId } = useAccounts()
  // The version being edited. Moves on only when somebody resolves a clash.
  const [base, setBase] = useState(transaction)
  const [draft, setDraft] = useState<Draft>(() => {
    const d = transaction ? draftFrom(transaction) : (start!)
    return { ...d, lines: withSpare(d.lines) }
  })
  const [problems, setProblems] = useState<Problems>(NO_PROBLEMS)
  const [asking, setAsking] = useState<'reconciled' | 'void' | 'delete' | null>(null)
  const [reason, setReason] = useState('')
  const [stale, setStale] = useState(false)
  const root = useRef<HTMLFormElement>(null)
  const requestId = useRequestId()
  const [done, setDone] = useState(false)

  const original = useMemo(() => (base ? comparable(draftFrom(base)) : comparable(emptyDraft(draft.currency))), [base, draft.currency])
  const dirty = comparable(draft) !== original
  useUnsavedWarning(dirty && !done)

  const left = imbalance(draft.lines, draft.currency)
  const balanced = isZero(left)
  const foreign = draft.lines.some((l) => l.account_id && (byId.get(l.account_id)?.currency ?? draft.currency) !== draft.currency)
  const reconciled = base ? touchesReconciled(base) : false

  // While a save is on its way the form stays as it was sent. Anything typed now would vanish with it.
  const edit = (change: (d: Draft) => Draft) => !save.isPending && setDraft(change)
  const set = (change: Partial<Draft>) => edit((d) => ({ ...d, ...change }))
  const setLine = (key: string, change: Partial<Line>) =>
    edit((d) => {
      let lines = d.lines.map((l) => (l.key === key ? forgetAmount(l, { ...l, ...change }, d.currency) : l))
      const line = lines.find((l) => l.key === key)
      // Choosing an account on an empty line offers whatever is still missing.
      if (change.account_id && line && !line.id && !line.debit && !line.credit) lines = absorb(lines, key, d.currency)
      return { ...d, lines: withSpare(lines) }
    })

  /**
   * The saved amount in the account's own currency belongs to the saved value. When that value or
   * the currency changes, ask for it again instead of changing the exchange rate unseen.
   */
  const forgetAmount = (old: Line, line: Line, currency: string): Line => {
    const unit = (l: Line) => (l.account_id && byId.get(l.account_id)?.currency) || currency
    if (unit(old) !== unit(line)) return { ...line, amount: '' }
    const saved = base?.splits.find((s) => s.id === line.id)
    if (!saved || unit(line) === currency || line.amount !== old.amount || line.amount !== absolute(saved.amount)) return line
    const [was, is] = [lineValue(old, currency), lineValue(line, currency)]
    return was !== null && is !== null && equal(was, is) ? line : { ...line, amount: '' }
  }

  const onError = (error: Error) => {
    if (isStale(error)) setStale(true)
    if (needsConfirming(error)) setAsking('reconciled')
    else if (asking !== 'void' || isStale(error)) setAsking(null)
  }

  const save = useWrite(
    ({ confirmed }: { confirmed: boolean }) => {
      const { body } = finish(draft, byId)
      if (!body) throw new Error('Check the marked fields.')
      if (base) {
        // The currency of an existing transaction is fixed, so it is not sent.
        const { currency: _currency, ...fields } = body
        return patch<Transaction>(`/transactions/${base.id}`, base.version, fields, confirmed ? { confirm_reconciled: true } : {})
      }
      return api<Transaction>('POST', '/transactions', { body: { ...body, request_id: requestId.idFor(body) } })
    },
    {
      onSuccess: () => {
        requestId.done()
        setDone(true)
        toast(base ? 'Changes saved' : 'Transaction added')
      },
      onError: (error) => {
        onError(error)
        if (error instanceof ApiError && error.field === 'date') setProblems({ date: error.message, lines: {} })
        // "splits.2.account_id" is the third line that was sent.
        const at = error instanceof ApiError && /^splits\.(\d+)(?:\.(\w+))?/.exec(error.field ?? '')
        const line = at && draft.lines.filter((l) => !isBlank(l))[+at[1]!]
        if (line) {
          const place = at[2] === 'account_id' ? 'account' : at[2] === 'amount' ? 'amount' : 'value'
          setProblems({ lines: { [line.key]: { [place]: error.message } } })
        }
      },
    },
  )

  const voidIt = useWrite(
    () =>
      api<Transaction>('POST', `/transactions/${base!.id}/void`, {
        body: { version: base!.version, reason: reason.trim(), ...(reconciled ? { confirm_reconciled: true } : {}) },
      }),
    { onSuccess: () => (setDone(true), toast('Transaction voided')), onError },
  )

  const remove = useWrite(
    () =>
      api<void>('DELETE', `/transactions/${base!.id}`, {
        params: { version: base!.version, confirm_reconciled: reconciled || undefined },
      }),
    { onSuccess: () => (setDone(true), toast('Transaction deleted')), onError },
  )

  // After `done` has reached the leave-page guard, so that closing does not ask.
  const saved = save.data ?? voidIt.data
  useEffect(() => {
    if (!done) return
    if (remove.isSuccess) (onDeleted ?? onCancel)()
    else if (saved) onSaved(saved)
    else onCancel()
    // eslint-disable-next-line react-hooks/exhaustive-deps -- runs once, on a landed write or Cancel
  }, [done])

  const cancel = () => {
    if (!dirty || askToLeave()) setDone(true)
  }

  const submit = () => {
    const result = finish(draft, byId)
    // An entry without an amount is nearly always a slip. One that is already in the book can still be edited.
    const nothing = !base && result.body && movesNothing(result.body)
    setProblems(nothing ? { ...result.problems, form: 'Enter an amount. Every line is zero.' } : result.problems)
    if (nothing) return
    if (!result.body) {
      requestAnimationFrame(() => root.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus())
      return
    }
    // The engine knows which edits disturb a reconciled line, so it decides when to ask.
    save.mutate({ confirmed: false })
  }

  const saveError = save.error && !isStale(save.error) && !needsConfirming(save.error) && !(save.error instanceof ApiError && save.error.field === 'date') ? save.error : null
  const removeError = remove.error && !isStale(remove.error) ? remove.error : null
  const total = add(...draft.lines.map((l) => (l.debit.trim() && parseInput(l.debit, draft.currency)) || '0'))
  const totalCredit = add(...draft.lines.map((l) => (l.credit.trim() && parseInput(l.credit, draft.currency)) || '0'))
  const cols = foreign
    ? 'md:grid-cols-[minmax(12rem,3fr)_minmax(8rem,2fr)_7.5rem_7.5rem_7.5rem_2rem]'
    : 'md:grid-cols-[minmax(12rem,3fr)_minmax(8rem,2fr)_8rem_8rem_2rem]'

  return (
    <>
      <form
        ref={root}
        noValidate
        aria-label={base ? 'Edit transaction' : 'New transaction'}
        className="space-y-4 px-4 py-4"
        onSubmit={(e) => {
          e.preventDefault()
          submit()
        }}
        onKeyDown={(e) => {
          if (e.key === 'Escape' && !dirty) cancel()
        }}
      >
        {reconciled && (
          <Notice>This transaction has been reconciled against a statement. Changing an amount or account can make that reconciliation wrong.</Notice>
        )}

        <div className="grid gap-3 sm:grid-cols-[9.5rem_7rem_minmax(0,1fr)]">
          <Field label="Date" error={problems.date}>
            <DateInput value={draft.date} onChange={(date) => set({ date })} autoFocus={!base} />
          </Field>
          <Field label="Number">
            <Input value={draft.num} onChange={(e) => set({ num: e.target.value })} />
          </Field>
          <Field label="Description">
            <Input value={draft.description} onChange={(e) => set({ description: e.target.value })} />
          </Field>
        </div>

        <div role="group" aria-label="Lines" className="ledger">
          <div className={cn('hidden gap-2 pb-1 text-sm font-medium md:grid', cols)} aria-hidden>
            <span>Account</span>
            <span>Memo</span>
            <span className="text-right">Debit</span>
            <span className="text-right">Credit</span>
            {foreign && <span className="text-right">In account currency</span>}
          </div>
          <div className="space-y-3 md:space-y-1.5">
            {draft.lines.map((line, i) => {
              const wrong = problems.lines[line.key]
              const account = line.account_id ? byId.get(line.account_id) : undefined
              const isForeign = account && account.currency !== draft.currency
              const n = i + 1
              return (
                <div key={line.key} className="border-t border-rule pt-3 md:border-0 md:pt-0">
                  <div className={cn('grid grid-cols-[1fr_1fr_auto] items-center gap-2', cols)}>
                    <AccountPicker
                      className="col-span-2 md:col-span-1"
                      aria-label={`Account, line ${n}`}
                      aria-invalid={wrong?.account ? true : undefined}
                      value={line.account_id}
                      onChange={(account_id) => setLine(line.key, { account_id })}
                    />
                    <Input
                      className={cn('col-span-3 md:col-span-1', HINT)}
                      aria-label={`Memo, line ${n}`}
                      placeholder="Memo"
                      value={line.memo}
                      onChange={(e) => setLine(line.key, { memo: e.target.value })}
                    />
                    <MoneyInput
                      className={HINT}
                      aria-label={`Debit, line ${n}`}
                      placeholder="Debit"
                      aria-invalid={wrong?.value ? true : undefined}
                      currency={draft.currency}
                      value={line.debit}
                      onChange={(debit) => setLine(line.key, debit ? { debit, credit: '' } : { debit })}
                    />
                    <MoneyInput
                      className={cn('col-span-2 md:col-span-1', HINT)}
                      aria-label={`Credit, line ${n}`}
                      placeholder="Credit"
                      aria-invalid={wrong?.value ? true : undefined}
                      currency={draft.currency}
                      value={line.credit}
                      onChange={(credit) => setLine(line.key, credit ? { credit, debit: '' } : { credit })}
                    />
                    {foreign &&
                      (isForeign ? (
                        <MoneyInput
                          className="col-span-3 md:col-span-1"
                          aria-label={`Amount in ${unitName(account.currency)}, line ${n}`}
                          placeholder={unitName(account.currency)}
                          aria-invalid={wrong?.amount ? true : undefined}
                          currency={account.currency}
                          value={line.amount}
                          onChange={(amount) => setLine(line.key, { amount })}
                        />
                      ) : (
                        <span className="hidden md:block" />
                      ))}
                    {!isBlank(line) && (
                      <Button
                        variant="quiet"
                        size="icon"
                        className="col-start-3 row-start-1 justify-self-end md:col-start-auto md:row-start-auto"
                        aria-label={`Remove line ${n}`}
                        onClick={() => edit((d) => ({ ...d, lines: withSpare(d.lines.filter((l) => l.key !== line.key)) }))}
                      >
                        <X />
                      </Button>
                    )}
                  </div>
                  {wrong && <p className="pt-1 text-sm text-negative">{[wrong.account, wrong.value, wrong.amount].filter(Boolean).join(' ')}</p>}
                </div>
              )
            })}
          </div>

          <div className={cn('mt-2 grid grid-cols-2 items-baseline gap-2', cols)}>
            <p
              role="status"
              className={cn('col-span-2 py-1 font-medium', balanced ? 'text-ink-soft' : 'text-negative')}
            >
              {balanced ? (
                'In balance'
              ) : (
                <>
                  Out of balance by <Money value={absolute(left)} currency={draft.currency} /> {draft.currency}. Add{' '}
                  {sign(left) > 0 ? 'credits' : 'debits'}.
                </>
              )}
            </p>
            <span className={cn('px-2 py-1 text-right', balanced ? 'grand-total' : 'subtotal')}>
              <span className="float-left text-ink-soft md:hidden">Debit</span>
              <Money value={total} currency={draft.currency} />
            </span>
            <span className={cn('px-2 py-1 text-right', balanced ? 'grand-total' : 'subtotal')}>
              <span className="float-left text-ink-soft md:hidden">Credit</span>
              <Money value={totalCredit} currency={draft.currency} />
            </span>
          </div>
        </div>

        <Field label="Notes" className="max-w-3xl">
          <Textarea value={draft.notes} onChange={(e) => set({ notes: e.target.value })} />
        </Field>

        {problems.form && <Notice tone="danger">{problems.form}</Notice>}
        {saveError && (
          <Notice tone="danger">
            {messageOf(saveError)}
            {!base && saveError instanceof ApiError && saveError.unconfirmed && ' If you save again, it will not be entered twice.'}
          </Notice>
        )}
        {removeError && <Notice tone="danger">{messageOf(removeError)}</Notice>}
        {stale && base && (
          <StaleNotice
            load={() => fetchTransaction(base.id)}
            show={(theirs) => <TransactionView transaction={theirs} />}
            onUseTheirs={(theirs) => {
              setBase(theirs)
              const d = draftFrom(theirs)
              setDraft({ ...d, lines: withSpare(d.lines) })
              setProblems(NO_PROBLEMS)
              setStale(false)
            }}
            onKeepMine={(theirs) => {
              const known = new Set(theirs.splits.map((s) => s.id))
              setBase(theirs)
              setDraft((d) => ({ ...d, lines: d.lines.map((l) => (l.id && !known.has(l.id) ? { ...l, id: undefined } : l)) }))
              setStale(false)
            }}
          />
        )}

        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" variant="primary" busy={save.isPending} disabled={!balanced || stale}>
            {base ? 'Save changes' : 'Add transaction'}
          </Button>
          <Button onClick={cancel} disabled={save.isPending}>
            Cancel
          </Button>
          {base && (
            <div className="flex gap-2 sm:ml-auto">
              <Button variant="quiet" disabled={dirty || stale} onClick={() => setAsking('void')}>
                Void
              </Button>
              <Button variant="quiet" className="text-negative" disabled={dirty || stale} onClick={() => setAsking('delete')}>
                Delete
              </Button>
            </div>
          )}
        </div>
      </form>
      {base ? (
        <div className="border-t border-rule">
          <Attachments kind="transaction" id={base.id} />
        </div>
      ) : (
        <p className="px-4 pb-4 text-sm text-ink-soft">To attach a receipt, add the transaction first, then open it.</p>
      )}

      <ConfirmDialog
        open={asking === 'reconciled'}
        onClose={() => setAsking(null)}
        title="Change a reconciled transaction?"
        description="It matches a statement you already reconciled. After this change the two may no longer agree."
        confirmLabel="Change it anyway"
        busy={save.isPending}
        onConfirm={() => save.mutate({ confirmed: true })}
      />
      <ConfirmDialog
        open={asking === 'delete'}
        onClose={() => setAsking(null)}
        title="Delete this transaction?"
        description={`${base?.description || 'This transaction'} will be removed from every account it touches.${
          reconciled ? ' It has been reconciled, so that reconciliation will no longer be right.' : ''
        } To keep a record that it existed, void it instead.`}
        confirmLabel="Delete transaction"
        busy={remove.isPending}
        onConfirm={() => remove.mutate(undefined)}
      />
      <FormDialog
        open={asking === 'void'}
        onClose={() => setAsking(null)}
        title="Void this transaction"
        description={`It stays in the book with a zero amount and your reason.${
          reconciled ? ' It has been reconciled, so that reconciliation will no longer be right.' : ''
        }`}
        submitLabel="Void transaction"
        danger
        busy={voidIt.isPending}
        error={voidIt.error && !isStale(voidIt.error) ? messageOf(voidIt.error) : undefined}
        onSubmit={() => (reason.trim() ? voidIt.mutate(undefined) : root.current?.ownerDocument.getElementById('void-reason')?.focus())}
      >
        <div className="space-y-1">
          <label htmlFor="void-reason" className="block text-sm font-medium">
            Reason
          </label>
          <Input id="void-reason" required value={reason} onChange={(e) => setReason(e.target.value)} />
        </div>
      </FormDialog>
    </>
  )
}
