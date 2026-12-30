/**
 * Exact money. Amounts are decimal strings everywhere ("60.00", "-1250.5"), and the
 * arithmetic here runs on BigInt. Never pass an amount through Number.
 */
export type Decimal = string

type Parts = { units: bigint; scale: number }

const DECIMAL = /^-?\d+(\.\d+)?$/
/** The engine sends a value with no finite decimal form as "1/3". It can be shown, but not added. */
const FRACTION = /^-?\d+\/\d+$/

function parts(value: Decimal): Parts {
  if (!DECIMAL.test(value)) throw new Error(`Not a decimal amount: ${JSON.stringify(value)}`)
  const [whole = '0', fraction = ''] = value.split('.')
  return { units: BigInt(whole + fraction), scale: fraction.length }
}

function text({ units, scale }: Parts): Decimal {
  const negative = units < 0n
  const digits = (negative ? -units : units).toString().padStart(scale + 1, '0')
  const whole = digits.slice(0, digits.length - scale)
  const fraction = scale ? `.${digits.slice(-scale)}` : ''
  return `${negative ? '-' : ''}${whole}${fraction}`
}

const raise = (p: Parts, scale: number): bigint => p.units * 10n ** BigInt(scale - p.scale)

export function add(...values: Decimal[]): Decimal {
  const all = values.map(parts)
  const scale = Math.max(0, ...all.map((p) => p.scale))
  return text({ units: all.reduce((sum, p) => sum + raise(p, scale), 0n), scale })
}

/** Exact: every decimal is kept. */
export function multiply(a: Decimal, b: Decimal): Decimal {
  const [x, y] = [parts(a), parts(b)]
  return text({ units: x.units * y.units, scale: x.scale + y.scale })
}

/** Half a unit goes away from zero, as the engine does it. */
export function round(value: Decimal, places: number): Decimal {
  const p = parts(value)
  if (p.scale <= places) return value
  const unit = 10n ** BigInt(p.scale - places)
  const half = p.units < 0n ? -unit / 2n : unit / 2n
  return text({ units: (p.units + half) / unit, scale: places })
}

export function negate(value: Decimal): Decimal {
  if (FRACTION.test(value)) return value.startsWith('-') ? value.slice(1) : `-${value}`
  const p = parts(value)
  return text({ units: -p.units, scale: p.scale })
}

export const subtract = (a: Decimal, b: Decimal): Decimal => add(a, negate(b))
export const absolute = (value: Decimal): Decimal => (sign(value) < 0 ? negate(value) : value)
export const isZero = (value: Decimal): boolean => sign(value) === 0

export function sign(value: Decimal): -1 | 0 | 1 {
  if (FRACTION.test(value)) return value.startsWith('-') ? -1 : 1
  const { units } = parts(value)
  return units < 0n ? -1 : units > 0n ? 1 : 0
}

export const compare = (a: Decimal, b: Decimal): -1 | 0 | 1 => sign(subtract(a, b))
export const equal = (a: Decimal, b: Decimal): boolean => compare(a, b) === 0

/**
 * Rewrite with exactly `places` decimals. Returns null if that would drop a digit
 * that matters: we never round what somebody typed.
 */
export function withPlaces(value: Decimal, places: number): Decimal | null {
  const p = parts(value)
  if (p.scale <= places) return text({ units: raise(p, places), scale: places })
  const cut = 10n ** BigInt(p.scale - places)
  return p.units % cut === 0n ? text({ units: p.units / cut, scale: places }) : null
}

/**
 * Read what a person typed: "1,234.50", "$60", "(12.00)", "-5", ".5", "7.".
 * Returns null for anything else, including badly placed commas such as "1,23",
 * which could mean 1.23 to somebody. With a currency, the sign of another one is refused.
 */
export function parseInput(typed: string, currency?: string): Decimal | null {
  let s = typed.trim().replace(/\u2212/g, '-')
  let negative = false
  const bracketed = /^\((.*)\)$/.exec(s)
  if (bracketed) {
    negative = true
    s = (bracketed[1] ?? '').trim()
    if (s.startsWith('-')) return null
  }
  const lead = /^(-?)\s*([$£€]?)\s*(.*)$/.exec(s)
  if (!lead) return null
  if (lead[1] === '-') negative = true
  if (lead[2] && currency && /^[A-Z]{3}$/.test(currency) && lead[2] !== symbolOf(currency)) return null
  s = lead[3] ?? ''
  if (!/^(\d{1,3}(,\d{3})+|\d+)?(\.\d*)?$/.test(s) || !/\d/.test(s)) return null
  const [whole = '', fraction = ''] = s.replace(/,/g, '').split('.')
  const p = parts(`${whole || '0'}${fraction ? `.${fraction}` : ''}`)
  return text({ units: negative ? -p.units : p.units, scale: p.scale })
}

const symbolOf = (currency: string): string | undefined =>
  new Intl.NumberFormat('en', { style: 'currency', currency, currencyDisplay: 'narrowSymbol' })
    .formatToParts(0)
    .find((p) => p.type === 'currency')?.value

/** Decimal places normally used by a currency: 2 for USD, 0 for JPY, 3 for KWD. */
export function currencyPlaces(currency: string | undefined): number {
  if (!currency || !/^[A-Z]{3}$/.test(currency)) return 2
  try {
    return new Intl.NumberFormat('en', { style: 'currency', currency }).resolvedOptions().maximumFractionDigits ?? 2
  } catch {
    return 2
  }
}

/**
 * For the screen: "1,234.50", "−1,234.50". Shows at least the currency's own decimals
 * and never hides extra ones.
 */
export function format(value: Decimal, currency?: string): string {
  if (FRACTION.test(value)) return value.replace('-', '\u2212')
  const places = currencyPlaces(currency)
  const p = parts(value)
  const shown = p.scale < places ? { units: raise(p, places), scale: places } : p
  const [whole = '0', fraction] = text({ units: shown.units < 0n ? -shown.units : shown.units, scale: shown.scale }).split('.')
  const grouped = whole.replace(/\B(?=(\d{3})+$)/g, ',')
  return `${shown.units < 0n ? '\u2212' : ''}${grouped}${fraction ? `.${fraction}` : ''}`
}
