import { debitCredit } from './splits'
import { format } from './money'
import type { AuditEntry, Split } from './types'

const VERBS: Record<string, string> = {
  create: 'Added', add: 'Added', update: 'Changed', delete: 'Deleted', void: 'Voided', unvoid: 'Restored', post: 'Posted', unpost: 'Unposted',
  copy: 'Copied', duplicate: 'Copied', apply_credit: 'Used credit on',
}

// The words the screens use, where the API's name for the record is another one.
const NOUNS: Record<string, string> = {
  users: 'person', attachments: 'file', scheduled: 'schedule', securities: 'stock or fund', tax_tables: 'tax', terms: 'payment terms',
}

const WHOLE: Record<string, string> = {
  'reconcile.finish': 'Reconciled account', 'reconcile.undo': 'Undid reconciliation', 'import.confirm': 'Imported statement',
  'book.export': 'Exported the whole book', 'book.import': 'Imported a whole book', 'book.update_settings': 'Changed settings',
  'settings.logo': 'Changed logo', 'setup.apply_chart': 'Added starter accounts', 'setup.opening_balances': 'Entered opening balances',
  'scheduled.process': 'Posted or skipped schedules', 'scheduled.run_automatic': 'Posted automatic schedules',
  'budgets.set_amounts': 'Changed budget amounts', 'budgets.fill': 'Filled budget from past figures',
  'investments.buy': 'Bought shares', 'investments.sell': 'Sold shares', 'investments.dividend': 'Recorded dividend',
  'investments.split': 'Recorded stock split', 'investments.work_out_gains': 'Worked out gains', 'payments.unapply': 'Took payment off',
  'quotes.answer': 'Marked quote', 'quotes.invoice': 'Made invoice from quote',
}

/** "transactions.create" becomes "Added transaction". New kinds of record read well without a change here. */
export function whatHappened(op: string): string {
  if (WHOLE[op]) return WHOLE[op]
  const [things = '', action = ''] = op.split('.')
  const one = NOUNS[things] ?? things.replace(/ies$/, 'y').replace(/s$/, '').replace(/_/g, ' ')
  return VERBS[action] ? `${VERBS[action]} ${one}` : `${capital(one)}: ${action.replace(/_/g, ' ')}`
}

const capital = (text: string) => `${text[0]?.toUpperCase() ?? ''}${text.slice(1)}`

const LABELS: Record<string, string> = { splits: 'Lines', num: 'Number', at: 'Time', op: 'Action', full_name: 'Full name', printed_note: 'Printed note', intro: 'Text above the prices', notes: 'Internal notes' }

type Fields = Record<string, unknown>
const fieldsOf = (value: unknown): Fields => (value && typeof value === 'object' && !Array.isArray(value) ? (value as Fields) : {})

/** The name of the record, whichever field holds it. */
export function subject(entry: AuditEntry): string {
  const o = { ...fieldsOf(entry.before), ...fieldsOf(entry.after) }
  if (typeof o.owner_name === 'string') return [o.number, o.owner_name].filter(Boolean).join(', ')
  // "NYSE::ACME" is a stock on an exchange. A currency has no such prefix.
  if (typeof o.commodity === 'string') return o.commodity.replace(/^.*::/, '')
  for (const key of ['full_name', 'description', 'name', 'email', 'num']) if (typeof o[key] === 'string' && o[key]) return o[key]
  return ''
}

// Bookkeeping of ours that tells a reader nothing, and balances, which change by themselves.
const SKIP = new Set(['id', 'sha256', 'object_id', 'version', 'balance', 'reconciled_balance', 'total_balance', 'created_at', 'updated_at'])

const line = (s: Split): string => {
  const { debit, credit } = debitCredit(s.value)
  return `${s.account_name}: ${debit ? `debit ${format(debit)}` : `credit ${format(credit)}`}${s.memo ? ` (${s.memo})` : ''}`
}

function show(key: string, value: unknown): string {
  if (value === null || value === undefined || value === '') return ''
  if (typeof value === 'boolean') return value ? 'Yes' : ''
  if (key === 'splits' && Array.isArray(value)) return (value as Split[]).map(line).join('\n')
  if (Array.isArray(value)) return value.map((v) => show('', v)).filter(Boolean).join('\n')
  if (typeof value === 'object') {
    return Object.entries(value)
      .filter(([k]) => !hidden(k))
      .map(([k, v]) => [labelOf(k), show(k, v)])
      .filter(([, text]) => text)
      .map(([label, text]) => `${label}: ${text}`)
      .join(', ')
  }
  return `${value as string | number}`
}

const hidden = (key: string) => SKIP.has(key) || key.endsWith('_id')
const labelOf = (key: string) => LABELS[key] ?? capital(key.replace(/_name$/, '').replace(/_/g, ' '))

export type Change = { label: string; before: string; after: string }

/** Only what differs, as text. A new or deleted record lists everything it had. */
export function changes(entry: AuditEntry): Change[] {
  const before = fieldsOf(entry.before)
  const after = fieldsOf(entry.after)
  const keys = [...new Set([...Object.keys(before), ...Object.keys(after)])].filter((k) => !hidden(k))
  return keys
    .map((key) => ({
      label: labelOf(key),
      before: show(key, before[key]),
      after: show(key, after[key]),
    }))
    .filter((c) => c.before !== c.after)
}
