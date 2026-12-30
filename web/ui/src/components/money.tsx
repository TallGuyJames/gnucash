import { forwardRef, type ComponentProps } from 'react'

import { unitName } from '@/lib/accounts'
import { cn } from '@/lib/cn'
import { currencyPlaces, format, parseInput, sign, withPlaces, type Decimal } from '@/lib/money'
import { useMe } from '@/lib/queries'
import { Input } from './ui'

/** An amount on screen. Negative is red and carries a minus sign, so colour is never the only clue. */
export function Money({
  value,
  currency,
  showCurrency,
  className,
}: {
  value: Decimal | null | undefined
  currency?: string
  /** Add the currency code. Use it when the amount is not in the book's main currency. */
  showCurrency?: boolean
  className?: string
}) {
  if (value === null || value === undefined) return null
  return (
    <span className={cn('figures', sign(value) < 0 && 'text-negative', className)}>
      {format(value, currency)}
      {showCurrency && currency && <span className="ml-1 text-ink-soft">{unitName(currency)}</span>}
    </span>
  )
}

/** An amount that names its currency whenever that is not the book's main one. For lists and sentences where nothing else says it. */
export function NamedMoney(props: Omit<ComponentProps<typeof Money>, 'showCurrency'>) {
  const main = useMe().data?.currency
  return <Money {...props} showCurrency={Boolean(main) && props.currency !== main} />
}

type MoneyInputProps = Omit<ComponentProps<'input'>, 'value' | 'onChange' | 'type'> & {
  /** Raw text. Read it with parseInput. */
  value: string
  onChange: (text: string) => void
  currency?: string
}

/** Keeps exactly what was typed, then tidies "1,234.5" to "1234.50" on leaving, if that changes nothing. */
export const MoneyInput = forwardRef<HTMLInputElement, MoneyInputProps>(function MoneyInput(
  { value, onChange, currency, className, onBlur, ...rest },
  ref,
) {
  return (
    <Input
      ref={ref}
      type="text"
      inputMode="decimal"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      onBlur={(e) => {
        const read = parseInput(value, currency)
        const tidy = read === null ? null : withPlaces(read, currencyPlaces(currency))
        if (tidy !== null && tidy !== value) onChange(tidy)
        onBlur?.(e)
      }}
      className={cn('figures text-right', className)}
      {...rest}
    />
  )
})
