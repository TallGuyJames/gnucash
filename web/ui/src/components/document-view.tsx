import { Fragment, type ReactNode } from 'react'

import { printedLabel, short, sideOf } from '@/lib/business'
import type { BusinessDocument, DocumentLine } from '@/lib/business-types'
import { format, isZero } from '@/lib/money'
import { DocumentLink, OwnerLink, PaymentLink } from './business-links'
import { DateText } from './date-text'
import { Money } from './money'

export function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-sm text-ink-soft">{label}</dt>
      <dd className="break-words">{children}</dd>
    </div>
  )
}

/** Totals as the engine worked them out. */
export function Totals({ document: d }: { document: BusinessDocument }) {
  const row = (label: ReactNode, value: string, className = '') => (
    <div className={`flex justify-between gap-6 px-2 py-1 ${className}`}>
      <dt>{label}</dt>
      <dd>
        <Money value={value} currency={d.currency} />
      </dd>
    </div>
  )
  return (
    <dl className="ledger ml-auto w-full max-w-xs">
      {row('Before tax', d.subtotal)}
      {d.taxes.map((t) => (
        <Fragment key={t.account_id}>{row(t.account_name.split(':').pop() || 'Tax', t.amount)}</Fragment>
      ))}
      {row(<span className="font-semibold">Total {d.currency}</span>, d.total, 'grand-total font-semibold')}
      {d.date_posted && !isZero(d.balance) && d.balance !== d.total && row(d.credit_note ? 'Left to use' : 'Left to pay', d.balance, 'font-semibold')}
    </dl>
  )
}

/** A document that cannot be edited: posted, seen by a viewer, or somebody else's version. */
export function DocumentView({ document: d }: { document: BusinessDocument }) {
  const side = sideOf(d.kind)
  const discount = (l: DocumentLine) => (l.discount_type === 'percent' ? `${short(l.discount!)}%` : <Money value={l.discount} currency={d.currency} />)
  const discounts = d.lines.some((l) => l.discount && !isZero(l.discount))
  return (
    <div className="space-y-5 px-4 py-4">
      <dl className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-3 lg:grid-cols-6">
        <Fact label={side.title}>
          <OwnerLink side={side} id={d.owner_id}>
            {d.owner_name}
          </OwnerLink>
        </Fact>
        <Fact label="Date">
          <DateText date={d.date_posted ?? d.date_opened} />
        </Fact>
        {d.due_date && !d.credit_note && (
          <Fact label="Due">
            <DateText date={d.due_date} />
          </Fact>
        )}
        {d.valid_until && (
          <Fact label="Valid until">
            <DateText date={d.valid_until} />
          </Fact>
        )}
        {d.terms_name && <Fact label="Terms">{d.terms_name}</Fact>}
        {d.reference && <Fact label="Reference">{d.reference}</Fact>}
      </dl>

      {d.intro && <p className="max-w-prose whitespace-pre-wrap">{d.intro}</p>}

      <table className="ledger w-full">
        <caption className="sr-only">Lines</caption>
        <thead>
          <tr className="border-b border-rule-strong text-left text-sm">
            <th className="py-1.5 pr-3 font-medium">Description</th>
            <th className="hidden py-1.5 pr-3 font-medium md:table-cell">Account</th>
            <th className="hidden py-1.5 pr-3 text-right font-medium sm:table-cell">Quantity</th>
            <th className="hidden py-1.5 pr-3 text-right font-medium sm:table-cell">Price</th>
            {discounts && <th className="hidden py-1.5 pr-3 text-right font-medium md:table-cell">Discount</th>}
            <th className="hidden py-1.5 pr-3 font-medium md:table-cell">Tax</th>
            <th className="py-1.5 text-right font-medium">Amount</th>
          </tr>
        </thead>
        <tbody>
          {d.lines.map((l) => (
            <tr key={l.id} className="border-b border-rule align-baseline">
              <td className="py-1.5 pr-3">
                {l.description || 'No description'}
                <span className="block text-sm text-ink-soft md:hidden">{l.account_name}</span>
                <span className="figures block text-sm text-ink-soft sm:hidden">
                  {format(short(l.quantity), 'JPY')} at <Money value={l.price} currency={d.currency} />
                </span>
                {/* Its column is hidden here, and without it the amount looks wrong. */}
                {l.discount && !isZero(l.discount) && <span className="figures block text-sm text-ink-soft md:hidden">Discount {discount(l)}</span>}
              </td>
              <td className="hidden py-1.5 pr-3 md:table-cell">{l.account_name}</td>
              <td className="hidden py-1.5 figures pr-3 text-right sm:table-cell">
                {format(short(l.quantity), 'JPY')}
              </td>
              <td className="hidden py-1.5 pr-3 text-right sm:table-cell">
                <Money value={l.price} currency={d.currency} />
              </td>
              {discounts && (
                <td className="hidden py-1.5 pr-3 text-right md:table-cell">
                  {l.discount && !isZero(l.discount) && discount(l)}
                </td>
              )}
              <td className="hidden py-1.5 pr-3 md:table-cell">
                {l.taxable && l.tax_table_name}
                {l.taxable && l.tax_included && <span className="text-ink-soft"> (included)</span>}
              </td>
              <td className="py-1.5 text-right">
                <Money value={l.subtotal} currency={d.currency} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <Totals document={d} />

      {d.applied.length > 0 && (
        <section aria-label="Payments and credits">
          <h2 className="pb-1 font-semibold">Payments and credits</h2>
          <ul className="ledger max-w-2xl">
            {d.applied.map((a) => (
              <li key={a.transaction_id} className="flex flex-wrap items-baseline justify-between gap-x-4 border-t border-rule py-1.5">
                <span>
                  <DateText date={a.date} />{' '}
                  <PaymentLink id={a.transaction_id}>{a.kind === 'credit' ? 'Credit used' : `Payment ${a.number}`.trim()}</PaymentLink>
                  {a.documents.map((other) => (
                    <span key={other.id}>
                      ,{' '}
                      <DocumentLink kind={d.kind} id={other.id}>
                        {other.label}
                      </DocumentLink>
                    </span>
                  ))}
                </span>
                <Money value={a.amount} currency={d.currency} />
              </li>
            ))}
          </ul>
        </section>
      )}
      {(d.printed_note || d.notes) && (
        <dl className="space-y-3">
          {d.printed_note && (
            <Fact label={printedLabel(d)}>
              <span className="block max-w-prose whitespace-pre-wrap">{d.printed_note}</span>
            </Fact>
          )}
          {d.notes && (
            <Fact label="Internal, never printed">
              <span className="block max-w-prose whitespace-pre-wrap">{d.notes}</span>
            </Fact>
          )}
        </dl>
      )}
    </div>
  )
}
