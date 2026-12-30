import { forwardRef, type ComponentProps } from 'react'

import { cn } from '@/lib/cn'
import { addDays, isIsoDate, today } from '@/lib/dates'
import { Input } from './ui'

type Props = Omit<ComponentProps<'input'>, 'value' | 'onChange' | 'type'> & { value: string; onChange: (iso: string) => void }

/** The browser's date field, plus the ledger keys: + next day, - previous day, t today. */
export const DateInput = forwardRef<HTMLInputElement, Props>(function DateInput({ value, onChange, className, onKeyDown, ...rest }, ref) {
  return (
    <Input
      ref={ref}
      type="date"
      value={value}
      max="9999-12-31"
      title="Press + or - to change the day, t for today"
      onChange={(e) => onChange(e.target.value)}
      onKeyDown={(e) => {
        if (!e.ctrlKey && !e.metaKey && !e.altKey) {
          const from = isIsoDate(value) ? value : today()
          const next =
            e.key === '+' || e.key === '=' ? addDays(from, 1) : e.key === '-' ? addDays(from, -1) : e.key === 't' ? today() : null
          if (next) {
            e.preventDefault()
            onChange(next)
          }
        }
        onKeyDown?.(e)
      }}
      className={cn('figures', className)}
      {...rest}
    />
  )
})
