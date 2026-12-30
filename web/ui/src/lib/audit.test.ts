import { expect, it } from 'vitest'

import { PAPER } from '@/test/app'
import { changes, subject, whatHappened } from './audit'
import type { AuditEntry } from './types'

const entry = (extra: Partial<AuditEntry>): AuditEntry => ({ id: 1, at: '2026-03-02T10:00:00Z', email: 'pat@example.com', op: 'transactions.update', object_id: PAPER.id, outcome: 'ok', before: null, after: null, ...extra })

it('names what happened, also for records it has never heard of', () => {
  expect(whatHappened('transactions.create')).toBe('Added transaction')
  expect(whatHappened('users.delete')).toBe('Deleted person')
  expect(whatHappened('tax_tables.update')).toBe('Changed tax table')
  expect(whatHappened('book.close_period')).toBe('Book: close period')
})

it('lists only what differs', () => {
  const after = { ...PAPER, description: 'Paper', version: 'v2' }
  expect(changes(entry({ before: PAPER, after }))).toEqual([{ label: 'Description', before: 'Paper and toner', after: 'Paper' }])
  expect(subject(entry({ before: PAPER, after }))).toBe('Paper')
})

it('reads a deletion in full', () => {
  const found = changes(entry({ before: PAPER, after: null }))
  expect(found.find((c) => c.label === 'Lines')?.before).toContain('Expenses:Office supplies: debit 100.00')
  expect(found.every((c) => c.after === '')).toBe(true)
})
