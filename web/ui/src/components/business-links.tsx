import { Link } from '@tanstack/react-router'
import type { ReactNode } from 'react'

import { documentTitle, STATUS, useOwnerChoices, useTerms, type Side } from '@/lib/business'
import type { DocumentSummary } from '@/lib/business-types'
import { messageOf } from '@/lib/api'
import { Notice } from './states'
import { Select, Tag } from './ui'

const LINK = 'underline-offset-2 hover:underline'

export function OwnerLink({ side, id, children }: { side: Side; id: string; children: ReactNode }) {
  return (
    <Link to={side.name === 'customer' ? '/customers/$ownerId' : '/vendors/$ownerId'} params={{ ownerId: id }} className={LINK}>
      {children}
    </Link>
  )
}

export function DocumentLink({ kind, id, children }: { kind: DocumentSummary['kind']; id: string; children: ReactNode }) {
  return (
    <Link to={kind === 'quote' ? '/quotes/$documentId' : kind === 'invoice' ? '/invoices/$documentId' : '/bills/$documentId'} params={{ documentId: id }} className={LINK}>
      {children}
    </Link>
  )
}

export function PaymentLink({ id, children }: { id: string; children: ReactNode }) {
  return (
    <Link to="/payments/$paymentId" params={{ paymentId: id }} className={LINK}>
      {children}
    </Link>
  )
}

export function StatusTag({ document: d }: { document: Pick<DocumentSummary, 'status' | 'credit_note'> }) {
  if (d.credit_note && d.status === 'paid') return <Tag>Used</Tag>
  return <Tag tone={d.status === 'overdue' ? 'caution' : 'plain'}>{STATUS[d.status]}</Tag>
}

export const documentName = (d: Pick<DocumentSummary, 'kind' | 'credit_note' | 'number'>) => `${documentTitle(d)} ${d.number}`

type Control = { id?: string; 'aria-invalid'?: boolean; 'aria-describedby'?: string }

export function OwnerSelect({
  side, value, onChange, empty = `Choose a ${side.name}`, keep, ...aria
}: Control & {
  side: Side
  value: string
  onChange: (id: string) => void
  empty?: string
  /** One that is chosen already, but may not be active any more. */
  keep?: { id: string; name: string }
  autoFocus?: boolean
}) {
  const choices = useOwnerChoices(side)
  if (choices.error) return <Notice tone="danger">{messageOf(choices.error)}</Notice>
  return (
    <Select {...aria} value={value} aria-busy={choices.isPending} onChange={(e) => onChange(e.target.value)}>
      <option value="">{choices.isPending ? 'Loading' : empty}</option>
      {keep && !choices.data?.some((o) => o.id === keep.id) && <option value={keep.id}>{keep.name}</option>}
      {choices.data?.map((o) => (
        <option key={o.id} value={o.id}>
          {o.name}
        </option>
      ))}
    </Select>
  )
}

export function TermsSelect({ value, onChange, usual, ...aria }: Control & { value: string; onChange: (id: string) => void; usual?: string }) {
  const terms = useTerms().data ?? []
  return (
    <Select {...aria} value={value} onChange={(e) => onChange(e.target.value)}>
      {usual !== undefined && <option value="usual">{usual}</option>}
      <option value="">No terms</option>
      {terms.map((t) => (
        <option key={t.id} value={t.id}>
          {t.name}
        </option>
      ))}
    </Select>
  )
}
