import { dateParts } from '@/lib/dates'

/** A date in the reader's own order. Digits line up in columns; the slashes stay narrow. */
export function DateText({ date }: { date: string }) {
  return (
    <time dateTime={date} className="figures">
      {dateParts(date).map((part, i) =>
        part.type === 'literal' ? (
          <span key={i} className="normal-nums">
            {part.value}
          </span>
        ) : (
          part.value
        ),
      )}
    </time>
  )
}
