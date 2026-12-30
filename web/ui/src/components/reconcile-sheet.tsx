import { useMutation } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Check } from 'lucide-react'
import { useEffect, useRef, useState, type KeyboardEvent } from 'react'

import { AccountPicker } from '@/components/account-picker'
import { DataTable } from '@/components/data-table'
import { DateInput } from '@/components/date-input'
import { DateText } from '@/components/date-text'
import { ConfirmDialog, FormDialog } from '@/components/dialog'
import { Money, MoneyInput, NamedMoney } from '@/components/money'
import { Sheet } from '@/components/page'
import { RowMenu } from '@/components/row-menu'
import { Empty, Notice } from '@/components/states'
import { toast } from '@/components/toast'
import { Button, Field, Input, Select } from '@/components/ui'
import { canPost } from '@/lib/accounts'
import { api, ApiError, isStale, messageOf, useRequestId } from '@/lib/api'
import { asOnStatement, count, inColumn, moneyColumns, type ReconcileItem, type ReconcileView } from '@/lib/bank'
import { useStoreReconcile } from '@/lib/bank-queries'
import { useIsPhone } from '@/lib/hooks'
import { isZero, negate, parseInput, sign } from '@/lib/money'
import { useWrite } from '@/lib/queries'
import { useSaveQueue } from '@/lib/save-queue'
import type { Account } from '@/lib/types'
import { StatementFields, useStatementForm } from './statement-form'

const SHOWN = 300
const BATCH = 5000

/** The tick list. Every tick is saved at once, so leaving the page only pauses the work. */
export function ReconcileSheet({ account, view, reload }: { account: Account; view: ReconcileView; reload: () => void }) {
  const path = `/accounts/${account.id}/reconcile`
  const store = useStoreReconcile(account.id)
  const isPhone = useIsPhone()
  const [open, setOpen] = useState<'statement' | 'entry' | 'discard' | null>(null)
  const [shown, setShown] = useState(SHOWN)
  const [active, setActive] = useState(0)
  const boxes = useRef<(HTMLInputElement | null)[]>([])
  const heads = moneyColumns(account.type)
  const close = () => setOpen(null)

  const marks = useSaveQueue<string, boolean>(async (batch) => {
    for (const cleared of [true, false]) {
      const ids = [...batch].filter(([, value]) => value === cleared).map(([id]) => id)
      for (let i = 0; i < ids.length; i += BATCH) {
        await store(await api<ReconcileView>('POST', `${path}/marks`, { body: { split_ids: ids.slice(i, i + BATCH), cleared } }))
      }
    }
  })
  const pending = marks.pending
  const items = pending.size ? view.items.map((i) => ({ ...i, cleared: pending.get(i.split_id) ?? i.cleared })) : view.items
  const rows = items.slice(0, shown)
  const ticked = items.filter((i) => i.cleared).length
  const matches = isZero(view.difference)

  const suggest = useMutation({
    mutationFn: () => api<{ split_ids: string[] | null }>('POST', `${path}/suggest`),
    onSuccess: ({ split_ids }) => {
      if (!split_ids) return
      const chosen = new Set(split_ids)
      marks.put(items.filter((i) => i.cleared !== chosen.has(i.split_id)).map((i) => [i.split_id, chosen.has(i.split_id)]))
    },
  })
  const finish = useWrite(() => api<{ count: number }>('POST', `${path}/finish`, { body: { version: view.version } }), {
    onSuccess: async (done) => {
      toast(`Reconciled. ${count(done.count, 'transaction')} matched to the statement`)
      await store(null)
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) reload()
    },
  })
  const discard = useWrite(() => api<unknown>('DELETE', path, { params: { version: view.version } }), {
    onSuccess: () => store(null),
    onError: (error) => isStale(error) && reload(),
  })

  // One stop in the tab order for the whole list; the arrows move inside it.
  const current = Math.min(active, Math.max(rows.length - 1, 0))
  const go = (to: number) => {
    const next = Math.max(0, Math.min(to, rows.length - 1))
    setActive(next)
    boxes.current[next]?.focus()
  }
  const onKey = (e: KeyboardEvent, index: number, item: ReconcileItem) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return
    const to = { ArrowDown: index + 1, ArrowUp: index - 1, PageDown: index + 10, PageUp: index - 10, Home: 0, End: rows.length - 1 }[e.key]
    if (to !== undefined) {
      e.preventDefault()
      go(to)
    } else if (e.key === 'Enter') {
      e.preventDefault()
      tick(item)
      go(index + 1)
    }
  }
  const tick = (item: ReconcileItem) => {
    suggest.reset()
    marks.put([[item.split_id, !item.cleared]])
  }
  const tickAll = (cleared: boolean) => {
    suggest.reset()
    marks.put(items.filter((i) => i.cleared !== cleared).map((i) => [i.split_id, cleared]))
  }

  // Straight to work: whoever pressed "Start" from the keyboard lands on the first line.
  useEffect(() => {
    if (!window.matchMedia?.('(pointer: coarse)').matches) boxes.current[0]?.focus({ preventScroll: true })
  }, [])

  const index = new Map(rows.map((item, i) => [item.split_id, i]))
  const box = (item: ReconcileItem) => {
    const i = index.get(item.split_id) ?? 0
    return (
      <input
        type="checkbox"
        ref={(node) => void (boxes.current[i] = node)}
        className="size-4 scroll-mb-40 scroll-mt-16 align-middle accent-[var(--accent)] pointer-coarse:size-5"
        aria-label={`${item.description || 'No description'}, ${item.date}`}
        tabIndex={i === current ? 0 : -1}
        checked={item.cleared}
        onFocus={() => setActive(i)}
        onChange={() => tick(item)}
        onKeyDown={(e) => onKey(e, i, item)}
      />
    )
  }
  const text = (item: ReconcileItem) => (
    <>
      {item.description || <span className="text-ink-soft">No description</span>}
      {item.memo && item.memo !== item.description && <span className="ml-2 text-sm text-ink-soft">{item.memo}</span>}
    </>
  )

  return (
    <div>
      <div className="flex flex-wrap items-center gap-2 px-4 pb-3 md:px-0">
        <p className="mr-auto">
          Statement of <DateText date={view.statement_date} />, balance{' '}
          <NamedMoney value={asOnStatement(view.ending_balance, account)} currency={account.currency} className="font-semibold" />{' '}
          <button type="button" className="ml-1 underline underline-offset-2" onClick={() => setOpen('statement')}>
            Change
          </button>
        </p>
        <Button busy={suggest.isPending} disabled={!marks.idle} onClick={() => suggest.mutate()}>
          Match for me
        </Button>
        <Button onClick={() => setOpen('entry')}>Add interest or a fee</Button>
        <RowMenu
          label="More actions"
          actions={[
            ticked < items.length ? { label: 'Tick all', run: () => tickAll(true) } : null,
            ticked > 0 ? { label: 'Clear all ticks', run: () => tickAll(false) } : null,
            { label: 'Stop reconciling', run: () => setOpen('discard'), danger: true },
          ]}
        />
      </div>

      <div className="space-y-3 empty:hidden [&:not(:empty)]:mb-3">
        {suggest.data?.split_ids === null && (
          <Notice tone="info">No single set of transactions was found that adds up to this statement, so nothing was ticked. Tick them by hand.</Notice>
        )}
        {suggest.error && <Notice tone="danger">{messageOf(suggest.error)}</Notice>}
        {marks.error !== null && (
          <Notice tone="danger" actions={<Button size="sm" onClick={marks.retry}>Save again</Button>}>
            Your last ticks are not saved. {messageOf(marks.error)}
          </Notice>
        )}
        {finish.error && (
          <Notice tone="danger">
            {isStale(finish.error) ? 'Someone else changed this at the same time. The list below is up to date now. Check it, then finish.' : finish.error instanceof ApiError && finish.error.unconfirmed
                ? 'The answer did not arrive, so it is not known yet whether this statement is finished. Press Finish again. Nothing is done twice.'
                : messageOf(finish.error)}
          </Notice>
        )}
      </div>

      <Sheet>
        {items.length === 0 ? (
          <Empty title="Nothing to tick">
            Every transaction up to the statement date is already reconciled. If the statement shows more, enter those first or import them.
          </Empty>
        ) : (
          <DataTable
            label={`Transactions up to the statement date in ${account.name}. Arrows move, Space ticks, Enter ticks and moves on`}
            rows={rows}
            rowKey={(i) => i.split_id}
            rowClassName={(i) => (i.cleared && !isPhone ? 'bg-rule/50' : undefined)}
            onRowClick={isPhone ? undefined : tick}
            columns={[
              { key: 'tick', header: <span className="sr-only">On the statement</span>, className: 'w-10', cell: box },
              { key: 'date', header: 'Date', className: 'whitespace-nowrap', cell: (i) => <DateText date={i.date} /> },
              { key: 'num', header: 'No.', cell: (i) => <span className="figures">{i.num}</span> },
              { key: 'description', header: 'Description', className: 'w-[40%]', cell: text },
              { key: 'transfer', header: 'Other account', className: 'w-[26%]', cell: (i) => i.transfer_label },
              { key: 'debit', header: heads.debit, align: 'right', className: 'min-w-[7rem]', cell: (i) => <Money value={inColumn(i.amount, 'debit')} currency={account.currency} /> },
              { key: 'credit', header: heads.credit, align: 'right', className: 'min-w-[7rem]', cell: (i) => <Money value={inColumn(i.amount, 'credit')} currency={account.currency} /> },
              {
                key: 'open',
                header: <span className="sr-only">Open</span>,
                className: 'w-14',
                cell: (i) => (
                  <Link
                    to="/transactions/$transactionId"
                    params={{ transactionId: i.transaction_id }}
                    tabIndex={index.get(i.split_id) === current ? 0 : -1}
                    aria-label={`Open ${i.description || 'transaction'}`}
                    className="text-sm underline underline-offset-2"
                  >
                    Open
                  </Link>
                ),
              },
            ]}
            phone={(i) => (
              <label className="-my-2.5 flex cursor-pointer items-start gap-3 py-2.5">
                {box(i)}
                <span className="grid min-w-0 flex-1 grid-cols-[minmax(0,1fr)_auto] gap-x-3">
                  <span className="min-w-0 break-words">{text(i)}</span>
                  <Money value={asOnStatement(i.amount, account)} currency={account.currency} className="font-medium" />
                  <span className="col-span-2 flex gap-2.5 text-sm text-ink-soft">
                    <DateText date={i.date} />
                    <span className="truncate">{i.transfer_label}</span>
                  </span>
                </span>
              </label>
            )}
          />
        )}
        {items.length > shown && (
          <div className="px-4 py-3">
            <Button onClick={() => setShown(shown + SHOWN)}>Show more ({(items.length - shown).toLocaleString()} left)</Button>
          </div>
        )}
      </Sheet>

      <section
        data-bottom-bar
        aria-label="Totals"
        className="sticky bottom-0 z-20 grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-6 gap-y-1 border-y-2 border-rule-strong bg-sheet px-4 py-2.5 md:flex md:border-x"
      >
        <Figure label="Last reconciled" className="hidden md:block">
          <Money value={asOnStatement(view.starting_balance, account)} currency={account.currency} />
        </Figure>
        <Figure label={`With ${count(ticked, 'tick')}`} className="hidden md:block">
          <Money value={asOnStatement(view.cleared_balance, account)} currency={account.currency} />
        </Figure>
        <Figure label="On the statement" className="hidden md:block">
          <Money value={asOnStatement(view.ending_balance, account)} currency={account.currency} />
        </Figure>
        <div role="status" aria-busy={marks.busy} className="md:ml-auto md:text-right">
          <p className="text-sm text-ink-soft">Difference</p>
          <p className="flex items-center gap-1.5 text-lg font-semibold md:justify-end">
            {matches && <Check className="size-4" aria-hidden />}
            <Money value={asOnStatement(view.difference, account)} currency={account.currency} />
            {matches && <span className="text-base font-normal">It matches</span>}
          </p>
        </div>
        <Button variant="primary" disabled={!matches || !marks.idle} busy={finish.isPending} onClick={() => finish.mutate(undefined)}>
          Finish
        </Button>
        <p className="col-span-2 text-sm text-ink-soft md:hidden">
          {count(ticked, 'tick')} of {items.length.toLocaleString()}. Saved as you go.
        </p>
      </section>
      <p className="hidden pt-2 text-sm text-ink-soft md:block">
        Ticks are saved as you go, so you can leave and come back. In the list, the arrow keys move, Space ticks, and Enter ticks and moves on.
      </p>

      {open === 'statement' && <StatementDialog account={account} view={view} onClose={close} />}
      {open === 'entry' && <EntryDialog account={account} view={view} onClose={close} />}
      <ConfirmDialog
        open={open === 'discard'}
        onClose={close}
        title="Stop reconciling?"
        description="The ticks for this statement are cleared. No transaction is changed or deleted."
        confirmLabel="Stop reconciling"
        busy={discard.isPending}
        error={discard.error ? messageOf(discard.error) : undefined}
        onConfirm={() => discard.mutate(undefined)}
      />
    </div>
  )
}

function Figure({ label, className, children }: { label: string; className?: string; children: React.ReactNode }) {
  return (
    <div className={className}>
      <p className="text-sm text-ink-soft">{label}</p>
      <p>{children}</p>
    </div>
  )
}

function StatementDialog({ account, view, onClose }: { account: Account; view: ReconcileView; onClose: () => void }) {
  const store = useStoreReconcile(account.id)
  const form = useStatementForm(account, view.statement_date, asOnStatement(view.ending_balance, account))
  // The version that was on screen when the dialog opened.
  const [version] = useState(view.version)
  const save = useMutation({
    mutationFn: (body: object) => api<ReconcileView>('PATCH', `/accounts/${account.id}/reconcile`, { body: { ...body, version } }),
    onSuccess: async (next) => {
      await store(next)
      onClose()
    },
    onError: form.refused,
  })
  return (
    <FormDialog
      open
      onClose={onClose}
      title="Change the statement"
      submitLabel="Save changes"
      busy={save.isPending}
      error={form.problem(save.error)}
      onSubmit={() => {
        const body = form.read()
        if (body) save.mutate(body)
      }}
    >
      <StatementFields form={form} account={account} />
    </FormDialog>
  )
}

/** Something the bank did by itself, found while reading the statement. */
function EntryDialog({ account, view, onClose }: { account: Account; view: ReconcileView; onClose: () => void }) {
  const requestId = useRequestId()
  const store = useStoreReconcile(account.id)
  const heads = moneyColumns(account.type)
  const [date, setDate] = useState(view.statement_date)
  const [side, setSide] = useState<'debit' | 'credit'>('credit')
  const [amount, setAmount] = useState('')
  const [other, setOther] = useState<string | null>(null)
  const [description, setDescription] = useState('')
  const [errors, setErrors] = useState<Record<string, string>>({})
  const save = useWrite(
    (body: object) => api<ReconcileView>('POST', `/accounts/${account.id}/reconcile/entry`, { body: { ...body, request_id: requestId.idFor(body) } }),
    {
      onSuccess: async (next) => {
        requestId.done()
        await store(next)
        toast('Added and ticked')
        onClose()
      },
      onError: (error) => {
        if (error instanceof ApiError && error.field) setErrors({ [error.field]: error.message })
      },
    },
  )
  const submit = () => {
    const read = parseInput(amount)
    const problems: Record<string, string> = {}
    if (!date) problems.date = 'Enter a date.'
    if (read === null || sign(read) <= 0) problems.amount = 'Enter an amount above zero.'
    if (!other) problems.account_id = 'Choose an account.'
    if (!description.trim()) problems.description = 'Enter a description.'
    setErrors(problems)
    if (Object.keys(problems).length || read === null) return
    save.mutate({ date, amount: side === 'debit' ? read : negate(read), account_id: other, description: description.trim() })
  }
  return (
    <FormDialog
      open
      onClose={onClose}
      title="Add interest or a fee"
      description="For something on the statement that is not in the book yet."
      submitLabel="Add and tick"
      busy={save.isPending}
      error={save.error && !Object.keys(errors).length ? messageOf(save.error) : undefined}
      onSubmit={submit}
    >
      <Field label="Description" error={errors.description}>
        <Input autoFocus placeholder="Monthly bank fee" value={description} onChange={(e) => setDescription(e.target.value)} />
      </Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Type">
          <Select value={side} onChange={(e) => setSide(e.target.value as 'debit' | 'credit')}>
            <option value="credit">{heads.credit}</option>
            <option value="debit">{heads.debit}</option>
          </Select>
        </Field>
        <Field label="Amount" error={errors.amount}>
          <MoneyInput value={amount} onChange={setAmount} currency={account.currency} />
        </Field>
      </div>
      <Field label="Account" error={errors.account_id} hint="Such as bank fees or interest income.">
        <AccountPicker value={other} onChange={setOther} allow={canPost} />
      </Field>
      <Field label="Date" error={errors.date}>
        <DateInput value={date} max={view.statement_date} onChange={setDate} />
      </Field>
    </FormDialog>
  )
}
