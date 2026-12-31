import { X } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'

import { canPost } from '@/lib/accounts'
import { api, ApiError, isStale, messageOf, useRequestId } from '@/lib/api'
import {
  fetchDocument, isBlankLine, lineFrom, lineTotal, newLine, printedLabel, readLines, short, typedDiscount, useOwnerChoices, useTaxTables,
  useTerms,
  type LineDraft, type LineProblems, type Side,
} from '@/lib/business'
import type { BusinessDocument, Owner } from '@/lib/business-types'
import { cn } from '@/lib/cn'
import { dateProblem, today } from '@/lib/dates'
import { useUnsavedWarning } from '@/lib/hooks'
import { patch } from '@/lib/landed'
import { isZero } from '@/lib/money'
import { useWrite } from '@/lib/queries'
import type { Account } from '@/lib/types'
import { AccountPicker } from './account-picker'
import { OwnerSelect, TermsSelect } from './business-links'
import { DateInput } from './date-input'
import { DocumentView, Totals } from './document-view'
import { Money, MoneyInput } from './money'
import { StaleNotice } from './stale'
import { Notice } from './states'
import { toast } from './toast'
import { Button, Checkbox, Field, Input, Select, Textarea } from './ui'

type Draft = {
  owner_id: string
  date: string
  number: string
  /** 'usual' leaves it to the customer's or vendor's own terms, '' is none. */
  terms: string
  reference: string
  notes: string
  printed_note: string
  // Quotes only.
  valid_until: string
  intro: string
  /** Undefined keeps what each line says. */
  tax_included: boolean | undefined
  lines: LineDraft[]
}

type Props = {
  side: Side
  /** Leave out for a new one. */
  document?: BusinessDocument
  creditNote?: boolean
  /** What a new one says on paper to begin with. */
  printedNote?: string
  /** Already chosen for a new one, and always known for an existing one. */
  owner?: Owner
  /** `post` when "Save and post" was used. */
  onSaved: (saved: BusinessDocument, post: boolean) => void
  onCancel?: () => void
}

const usualDiscount = (owner?: Owner) => (owner?.discount && !isZero(owner.discount) ? short(owner.discount) : '')

/** One empty line at the end, following the line above it. */
const withSpare = (lines: LineDraft[], owner?: Owner): LineDraft[] => {
  const last = lines[lines.length - 1]
  return last && isBlankLine(last) ? lines : [...lines, newLine({ account_id: last?.account_id ?? null, discount: usualDiscount(owner) })]
}

const draftFrom = (d: BusinessDocument, owner?: Owner): Draft => ({
  owner_id: d.owner_id,
  date: d.date_opened,
  number: d.number,
  terms: d.terms_id ?? '',
  reference: d.reference,
  notes: d.notes,
  printed_note: d.printed_note,
  valid_until: d.valid_until ?? '',
  intro: d.intro ?? '',
  tax_included: undefined,
  lines: withSpare(d.lines.map(lineFrom), owner),
})

const comparable = (d: Draft) => JSON.stringify({ ...d, lines: d.lines.filter((l) => !isBlankLine(l)).map(({ key: _key, saved: _saved, ...l }) => l) })

// The headings say this on a wide screen, so there it would only be noise.
const HINT = 'md:placeholder:text-transparent'

/** A draft invoice, bill or credit note. The engine works out every total when it is saved. */
export function DocumentEditor({ side, document, creditNote, printedNote = '', owner: given, onSaved, onCancel }: Props) {
  const choices = useOwnerChoices(side)
  const taxes = useTaxTables().data ?? []
  const terms = useTerms().data ?? []
  const [base, setBase] = useState(document)
  const [draft, setDraft] = useState<Draft>(() =>
    document
      ? draftFrom(document, given)
      : { owner_id: given?.id ?? '', date: today(), number: '', terms: 'usual', reference: '', notes: '', printed_note: printedNote, valid_until: '', intro: '', tax_included: undefined, lines: withSpare([], given) },
  )
  const [original, setOriginal] = useState(() => comparable(draft))
  const [problems, setProblems] = useState<{ fields: Record<string, string>; lines: Record<string, LineProblems> }>({ fields: {}, lines: {} })
  const [stale, setStale] = useState(false)
  const [done, setDone] = useState<{ saved: BusinessDocument; post: boolean } | null>(null)
  const root = useRef<HTMLFormElement>(null)
  const sent = useRef<string[]>([])
  const requestId = useRequestId()

  const owner = choices.data?.find((o) => o.id === draft.owner_id) ?? (given?.id === draft.owner_id ? given : undefined)
  const currency = base?.currency ?? owner?.currency
  const customer = side.name === 'customer'
  const quote = side.document === 'quote'
  const dirty = comparable(draft) !== original
  useUnsavedWarning(dirty && !done)

  const allow = useCallback((a: Account) => canPost(a) && !a.currency.includes('::') && (!currency || a.currency === currency), [currency])

  // Not while a save is on its way: its answer would replace what was typed meanwhile.
  const edit = (change: (d: Draft) => Draft) => !save.isPending && setDraft(change)
  const set = (change: Partial<Draft>) => edit((d) => ({ ...d, ...change }))
  const setLine = (key: string, change: Partial<LineDraft>) =>
    edit((d) => ({ ...d, lines: withSpare(d.lines.map((l) => (l.key === key ? { ...l, ...change } : l)), owner) }))
  const chooseOwner = (id: string) => {
    const next = choices.data?.find((o) => o.id === id)
    const [was, now] = [usualDiscount(owner), usualDiscount(next)]
    edit((d) => ({ ...d, owner_id: id, lines: d.lines.map((l) => (!l.saved && l.discount === was && l.discount_type === 'percent' ? { ...l, discount: now } : l)) }))
  }

  const save = useWrite(
    ({ body }: { body: Record<string, unknown>; post: boolean }) =>
      base
        ? patch<BusinessDocument>(`/${side.documents}/${base.id}`, base.version, body)
        : api<BusinessDocument>('POST', `/${side.documents}`, { body: { ...body, request_id: requestId.idFor(body) } }),
    {
      onSuccess: (saved, { post }) => {
        requestId.done()
        // When posting follows, its question says enough, and its button must stay free on a phone.
        if (!post) toast(quote ? `Quote ${saved.number} saved` : base ? 'Draft saved' : `${creditNote ? 'Credit note' : side.documentTitle} ${saved.number} saved as a draft`)
        setProblems({ fields: {}, lines: {} })
        if (base) {
          const next = draftFrom(saved, owner)
          setBase(saved)
          setDraft(next)
          setOriginal(comparable(next))
          if (post) onSaved(saved, true)
        } else setDone({ saved, post })
      },
      onError: (error) => {
        if (isStale(error)) return setStale(true)
        if (!(error instanceof ApiError) || !error.field) return
        // "lines.2.price" is the third line that was sent.
        const at = /^lines\.(\d+)(?:\.(\w+))?/.exec(error.field)
        const key = at && sent.current[+at[1]!]
        if (key) {
          const field = at[2] === 'tax_table_id' || at[2] === 'taxable' ? 'tax' : ((at[2] ?? 'price') as keyof LineProblems)
          setProblems({ fields: {}, lines: { [key]: { [field]: error.message } } })
        } else setProblems({ fields: { [error.field]: error.message }, lines: {} })
      },
    },
  )

  // After the leave-page guard has let go.
  useEffect(() => {
    if (done) onSaved(done.saved, done.post)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- runs once, when the draft exists
  }, [done])

  const submit = (post: boolean) => {
    if (stale || save.isPending) return
    if (base && !dirty) {
      if (post) onSaved(base, true)
      return
    }
    const fields: Record<string, string> = {}
    if (!draft.owner_id) fields.owner_id = `Choose a ${side.name}.`
    const badDate = dateProblem(draft.date)
    if (badDate) fields.date_opened = badDate
    const badUntil = draft.valid_until && dateProblem(draft.valid_until)
    if (badUntil) fields.valid_until = badUntil
    const read = readLines(side, draft.lines, draft.tax_included, currency)
    setProblems({ fields, lines: read.problems })
    if (Object.keys(fields).length || Object.keys(read.problems).length) {
      requestAnimationFrame(() => root.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus())
      return
    }
    sent.current = read.sent.map((l) => l.key)
    const body: Record<string, unknown> = {
      date_opened: draft.date,
      reference: draft.reference.trim(),
      notes: draft.notes,
      printed_note: draft.printed_note,
      lines: read.sent.map((l) => l.body),
      ...(draft.number.trim() ? { number: draft.number.trim() } : {}),
      ...(draft.terms === 'usual' ? {} : { terms_id: draft.terms || null }),
      ...(quote ? { valid_until: draft.valid_until || null, intro: draft.intro } : {}),
      ...(base ? {} : { owner_id: draft.owner_id, ...(quote ? {} : { credit_note: Boolean(creditNote) }) }),
    }
    save.mutate({ body, post })
  }

  const termsName = terms.find((t) => t.id === owner?.terms_id)?.name
  const usualTax = taxes.find((t) => t.id === owner?.tax_table_id)?.name
  const anyTax = taxes.length > 0 || draft.lines.some((l) => l.saved?.taxable)
  const taxIncluded = draft.tax_included ?? (base?.lines.length ? base.lines.every((l) => l.tax_included) : (owner?.tax_included ?? false))
  const known = new Set(['owner_id', 'date_opened', 'number', 'terms_id', 'reference', 'notes', 'printed_note', 'valid_until', 'intro'])
  const error = save.error && !isStale(save.error) && !(save.error instanceof ApiError && save.error.field && (known.has(save.error.field) || /^lines\.\d/.test(save.error.field))) ? save.error : null
  const cols = cn(
    customer && anyTax && 'md:grid-cols-[minmax(8rem,3fr)_minmax(9rem,2.4fr)_4.25rem_6.5rem_8.5rem_9rem_6.5rem_2rem]',
    customer && !anyTax && 'md:grid-cols-[minmax(8rem,3fr)_minmax(9rem,2.4fr)_4.25rem_6.5rem_8.5rem_6.5rem_2rem]',
    !customer && anyTax && 'md:grid-cols-[minmax(8rem,3fr)_minmax(9rem,2.4fr)_4.25rem_6.5rem_9rem_6.5rem_2rem]',
    !customer && !anyTax && 'md:grid-cols-[minmax(8rem,3fr)_minmax(9rem,2.4fr)_4.25rem_6.5rem_6.5rem_2rem]',
  )

  return (
    <form
      ref={root}
      noValidate
      aria-label={base ? `Edit ${side.document}` : `New ${side.document}`}
      className="space-y-5 px-4 py-4"
      onSubmit={(e) => {
        e.preventDefault()
        submit(false)
      }}
    >
      <div className="grid gap-x-4 gap-y-3 sm:grid-cols-2 lg:grid-cols-[minmax(14rem,2fr)_9.5rem_8rem_minmax(9rem,1fr)_minmax(9rem,1fr)]">
        <Field label={side.title} error={problems.fields.owner_id}>
          {base ? (
            <Input readOnly value={base.owner_name} />
          ) : (
            <OwnerSelect side={side} value={draft.owner_id} onChange={chooseOwner} keep={given} autoFocus={!given} />
          )}
        </Field>
        <Field label="Date" error={problems.fields.date_opened}>
          <DateInput value={draft.date} onChange={(date) => set({ date })} />
        </Field>
        <Field label="Number" error={problems.fields.number} hint={base ? undefined : 'Empty: the next one.'}>
          <Input value={draft.number} onChange={(e) => set({ number: e.target.value })} />
        </Field>
        <Field label="Payment terms" error={problems.fields.terms_id}>
          <TermsSelect value={draft.terms} onChange={(value) => set({ terms: value })} usual={base ? undefined : `As usual${owner ? `: ${termsName ?? 'none'}` : ''}`} />
        </Field>
        <Field label={customer ? 'Their reference' : 'Their bill number'} error={problems.fields.reference}>
          <Input value={draft.reference} onChange={(e) => set({ reference: e.target.value })} />
        </Field>
        {quote && (
          <Field label="Valid until" error={problems.fields.valid_until} hint="Empty: no end.">
            <DateInput value={draft.valid_until} onChange={(valid_until) => set({ valid_until })} />
          </Field>
        )}
      </div>

      {quote && (
        <Field label="Printed above the prices" error={problems.fields.intro} hint="The work, what it leaves out, and the terms.">
          <Textarea rows={8} maxLength={10000} value={draft.intro} onChange={(e) => set({ intro: e.target.value })} />
        </Field>
      )}

      <div role="group" aria-label="Lines" className="ledger">
        <div className={cn('hidden gap-2 pb-1 text-sm font-medium md:grid', cols)} aria-hidden>
          <span>Description</span>
          <span>{side.lineAccount}</span>
          <span className="text-right">Quantity</span>
          <span className="text-right">Price</span>
          {customer && <span className="text-right">Discount</span>}
          {anyTax && <span>Tax</span>}
          <span className="text-right">Amount</span>
        </div>
        <div className="space-y-3 md:space-y-1.5">
          {draft.lines.map((line, i) => {
            const wrong = problems.lines[line.key]
            const n = i + 1
            const clean = line.saved && comparable({ ...draft, lines: [line] }) === comparable({ ...draft, lines: [lineFrom(line.saved)] })
            const bad = (field: keyof LineProblems) => (wrong?.[field] ? true : undefined)
            const live = isBlankLine(line) ? null : lineTotal(line, taxIncluded, currency)
            return (
              <div key={line.key} className="border-t border-rule pt-3 md:border-0 md:pt-0">
                <div className={cn('grid grid-cols-6 items-center gap-2', cols)}>
                  <Input
                    className={cn('col-span-5 md:col-span-1', HINT)}
                    aria-label={`Description, line ${n}`}
                    placeholder="Description"
                    aria-invalid={bad('description')}
                    value={line.description}
                    onChange={(e) => setLine(line.key, { description: e.target.value })}
                  />
                  <AccountPicker
                    className="col-span-6 md:col-span-1"
                    aria-label={`${side.lineAccount}, line ${n}`}
                    placeholder={side.lineAccount}
                    aria-invalid={bad('account_id')}
                    allow={allow}
                    value={line.account_id}
                    onChange={(account_id) => setLine(line.key, { account_id })}
                  />
                  <Input
                    className={cn('figures col-span-2 text-right md:col-span-1', HINT)}
                    inputMode="decimal"
                    aria-label={`Quantity, line ${n}`}
                    placeholder="Quantity"
                    aria-invalid={bad('quantity')}
                    value={line.quantity}
                    onChange={(e) => setLine(line.key, { quantity: e.target.value })}
                  />
                  <MoneyInput
                    className={cn('col-span-2 md:col-span-1', HINT)}
                    aria-label={`Price, line ${n}`}
                    placeholder="Price"
                    aria-invalid={bad('price')}
                    currency={currency}
                    value={line.price}
                    onChange={(price) => setLine(line.key, { price })}
                  />
                  {customer && (
                    <div className="col-span-3 flex gap-1 md:col-span-1">
                      <Input
                        className={cn('figures min-w-0 flex-1 text-right', HINT)}
                        inputMode="decimal"
                        aria-label={`Discount, line ${n}`}
                        placeholder="Discount"
                        aria-invalid={bad('discount')}
                        value={line.discount}
                        onChange={(e) => setLine(line.key, typedDiscount(e.target.value))}
                      />
                      <Select
                        className="w-[4.25rem] shrink-0 px-1.5"
                        aria-label={`Discount in, line ${n}`}
                        value={line.discount_type}
                        onChange={(e) => setLine(line.key, { discount_type: e.target.value as LineDraft['discount_type'] })}
                      >
                        <option value="percent">%</option>
                        <option value="amount">{currency ?? 'Money'}</option>
                      </Select>
                    </div>
                  )}
                  {anyTax && (
                    <Select
                      className="col-span-3 md:col-span-1"
                      aria-label={`Tax, line ${n}`}
                      aria-invalid={bad('tax')}
                      value={line.tax}
                      onChange={(e) => setLine(line.key, { tax: e.target.value })}
                    >
                      {!line.saved && <option value="usual">{usualTax ? `Usual: ${usualTax}` : 'Usual tax'}</option>}
                      <option value="none">No tax</option>
                      {line.tax !== 'usual' && line.tax !== 'none' && !taxes.some((t) => t.id === line.tax) && (
                        <option value={line.tax}>{line.saved?.tax_table_name || 'Other tax'}</option>
                      )}
                      {taxes.map((t) => (
                        <option key={t.id} value={t.id}>
                          {t.name}
                        </option>
                      ))}
                    </Select>
                  )}
                  <span className={cn('col-span-3 text-right md:col-span-1', customer === anyTax && 'col-span-6', !clean && 'text-ink-soft')} title={clean ? undefined : taxIncluded ? 'With tax' : 'Before tax'}>
                    {clean ? <Money value={line.saved!.subtotal} currency={currency} /> : live && <Money value={live.value} currency={currency} className="text-ink-soft" />}
                    {!clean && live && !live.discounted && <span className="block text-sm">before discount</span>}
                  </span>
                  {!isBlankLine(line) && (
                    <Button
                      variant="quiet"
                      size="icon"
                      className="col-start-6 row-start-1 justify-self-end md:col-start-auto md:row-start-auto"
                      aria-label={`Remove line ${n}`}
                      onClick={() => edit((d) => ({ ...d, lines: withSpare(d.lines.filter((l) => l.key !== line.key), owner) }))}
                    >
                      <X />
                    </Button>
                  )}
                </div>
                {wrong && <p className="pt-1 text-sm text-negative">{Object.values(wrong).join(' ')}</p>}
              </div>
            )
          })}
        </div>
      </div>

      <div className="grid items-start gap-5 md:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="space-y-3">
          {anyTax && (
            <Checkbox label="Prices include tax" checked={taxIncluded} onChange={(e) => set({ tax_included: e.target.checked })} />
          )}
          <Field label={quote ? 'Printed below the prices' : printedLabel({ kind: side.document, credit_note: Boolean(base ? base.credit_note : creditNote) })} hint={customer && !quote && !(base ? base.credit_note : creditNote) ? 'For example, how to pay.' : undefined}>
            <Textarea value={draft.printed_note} onChange={(e) => set({ printed_note: e.target.value })} />
          </Field>
          <Field label="Internal, never printed">
            <Textarea value={draft.notes} onChange={(e) => set({ notes: e.target.value })} />
          </Field>
        </div>
        {base && !dirty ? (
          <Totals document={base} />
        ) : (
          <p role="status" className="text-ink-soft md:pt-6 md:text-right">
            Save to work out the total.
          </p>
        )}
      </div>

      {error && (
        <Notice tone="danger">
          {messageOf(error)}
          {!base && error instanceof ApiError && error.unconfirmed && ' If you save again, it will not be entered twice.'}
        </Notice>
      )}
      {stale && base && (
        <StaleNotice
          load={() => fetchDocument(side, base.id)}
          show={(theirs) => <DocumentView document={theirs} />}
          onUseTheirs={(theirs) => {
            const next = draftFrom(theirs, owner)
            setBase(theirs)
            setDraft(next)
            setOriginal(comparable(next))
            setStale(false)
            if (theirs.date_posted) onSaved(theirs, false)
          }}
          onKeepMine={(theirs) => {
            const there = new Set(theirs.lines.map((l) => l.id))
            setBase(theirs)
            // Still counts as changed, so that saving replaces their version.
            setOriginal('')
            setDraft((d) => ({ ...d, lines: d.lines.map((l) => (l.saved && !there.has(l.saved.id) ? { ...l, saved: undefined } : l)) }))
            setStale(false)
          }}
        />
      )}

      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant={dirty ? 'primary' : 'plain'} busy={save.isPending} disabled={stale || (Boolean(base) && !dirty)}>
          {quote ? 'Save quote' : 'Save draft'}
        </Button>
        {!quote && (
          <Button variant={dirty ? 'plain' : 'primary'} disabled={stale || save.isPending} onClick={() => submit(true)}>
            {dirty ? 'Save and post' : 'Post'}
          </Button>
        )}
        {onCancel && <Button onClick={onCancel}>Cancel</Button>}
      </div>
    </form>
  )
}
