import { debitCredit } from './splits'
import { format } from './money'
import type { AuditEntry, Split } from './types'

const VERBS: Record<string, string> = {
  create: 'Added', update: 'Changed', delete: 'Deleted', void: 'Voided', unvoid: 'Restored', post: 'Posted', unpost: 'Unposted',
}

const WHOLE: Record<string, string> = {
  'reconcile.finish': 'Reconciled account', 'reconcile.undo': 'Undid reconciliation', 'import.confirm': 'Imported statement',
  'book.export': 'Exported the whole book', 'book.import': 'Imported a whole book',
}

/** "transactions.create" becomes "Added transaction". New kinds of record read well without a change here. */
export function whatHappened(op: string): string {
  if (WHOLE[op]) return WHOLE[op]
  const [things = '', action = ''] = op.split('.')
  const one = things === 'users' ? 'person' : things.replace(/ies$/, 'y').replace(/s$/, '').replace(/_/g, ' ')
  return VERBS[action] ? `${VERBS[action]} ${one}` : `${one[0]?.toUpperCase() ?? ''}${one.slice(1)}: ${action.replace(/_/g, ' ')}`
}

const LABELS: Record<string, string> = { splits: 'Lines', num: 'Number', at: 'Time', op: 'Action' }

type Fields = Record<string, unknown>
const fieldsOf = (value: unknown): Fields => (value && typeof value === 'object' && !Array.isArray(value) ? (value as Fields) : {})

/** The name of the record, whichever field holds it. */
export function subject(entry: AuditEntry): string {
  const o = { ...fieldsOf(entry.before), ...fieldsOf(entry.after) }
  for (const key of ['full_name', 'description', 'name', 'email', 'num']) if (typeof o[key] === 'string' && o[key]) return o[key]
  return ''
}

// Bookkeeping of ours that tells a reader nothing, and balances, which change by themselves.
const SKIP = new Set(['id', 'version', 'balance', 'reconciled_balance', 'total_balance', 'parent_id', 'created_at', 'updated_at'])

const line = (s: Split): string => {
  const { debit, credit } = debitCredit(s.value)
  return `${s.account_name}: ${debit ? `debit ${format(debit)}` : `credit ${format(credit)}`}${s.memo ? ` (${s.memo})` : ''}`
}

function show(key: string, value: unknown): string {
  if (value === null || value === undefined || value === '') return ''
  if (typeof value === 'boolean') return value ? 'Yes' : ''
  if (key === 'splits' && Array.isArray(value)) return (value as Split[]).map(line).join('\n')
  return typeof value === 'object' ? JSON.stringify(value, null, 1) : `${value as string | number}`
}

export type Change = { label: string; before: string; after: string }

/** Only what differs, as text. A new or deleted record lists everything it had. */
export function changes(entry: AuditEntry): Change[] {
  const before = fieldsOf(entry.before)
  const after = fieldsOf(entry.after)
  const keys = [...new Set([...Object.keys(before), ...Object.keys(after)])].filter((k) => !SKIP.has(k))
  return keys
    .map((key) => ({
      label: LABELS[key] ?? `${key[0]?.toUpperCase() ?? ''}${key.slice(1).replace(/_/g, ' ')}`,
      before: show(key, before[key]),
      after: show(key, after[key]),
    }))
    .filter((c) => c.before !== c.after)
}
