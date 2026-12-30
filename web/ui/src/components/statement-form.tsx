import { useState } from 'react'

import { DateInput } from '@/components/date-input'
import { MoneyInput } from '@/components/money'
import { Field } from '@/components/ui'
import { ApiError, messageOf } from '@/lib/api'
import { asOnStatement } from '@/lib/bank'
import { isCreditType } from '@/lib/accounts'
import { isIsoDate } from '@/lib/dates'
import { parseInput } from '@/lib/money'
import type { Account } from '@/lib/types'

type Errors = { statement_date?: string; ending_balance?: string }

/** The two things a statement says: its date and its balance, in the sign the bank prints. */
export function useStatementForm(account: Account, startDate: string, startBalance = '') {
  const [date, setDate] = useState(startDate)
  const [balance, setBalance] = useState(startBalance)
  const [errors, setErrors] = useState<Errors>({})
  const onField = (error: unknown): error is ApiError => error instanceof ApiError && (error.field === 'statement_date' || error.field === 'ending_balance')
  return {
    date, setDate, balance, setBalance, errors,
    /** What to send, or null after showing what is wrong. */
    read() {
      const amount = parseInput(balance)
      const found: Errors = {}
      if (!isIsoDate(date)) found.statement_date = 'Enter the date on the statement.'
      if (amount === null) found.ending_balance = 'Enter the balance printed on the statement, such as 1,234.50.'
      setErrors(found)
      return amount === null || found.statement_date ? null : { statement_date: date, ending_balance: asOnStatement(amount, account) }
    },
    refused: (error: unknown) => void (onField(error) && setErrors({ [error.field as string]: error.message })),
    /** A problem that belongs to no field. */
    problem: (error: unknown) => (error && !onField(error) ? messageOf(error) : undefined),
  }
}

export function StatementFields({ form, account, hint }: { form: ReturnType<typeof useStatementForm>; account: Account; hint?: string }) {
  return (
    <>
      <Field label="Statement date" error={form.errors.statement_date} hint={hint}>
        <DateInput autoFocus value={form.date} onChange={form.setDate} />
      </Field>
      <Field
        label={isCreditType(account.type) ? 'Balance owed on the statement' : 'Ending balance on the statement'}
        error={form.errors.ending_balance}
      >
        <MoneyInput value={form.balance} onChange={form.setBalance} currency={account.currency} />
      </Field>
    </>
  )
}
