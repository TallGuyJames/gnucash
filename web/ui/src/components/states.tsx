import { AlertTriangle, Info } from 'lucide-react'
import type { ReactNode } from 'react'

import { messageOf } from '@/lib/api'
import { cn } from '@/lib/cn'
import { Button } from './ui'

export function Loading({ label = 'Loading' }: { label?: string }) {
  return (
    <p role="status" className="flex items-center gap-2.5 px-4 py-8 text-ink-soft">
      <span className="spinner" aria-hidden />
      {label}
    </p>
  )
}

/** Say what is missing and offer the next step. */
export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="max-w-prose space-y-2 px-4 py-8">
      <p className="text-lg font-medium">{title}</p>
      {children && <p className="text-ink-soft">{children}</p>}
      {action && <div className="pt-2">{action}</div>}
    </div>
  )
}

export function ErrorState({ error, retry }: { error: unknown; retry?: () => void }) {
  return (
    <div role="alert" className="max-w-prose space-y-3 px-4 py-8">
      <p className="text-lg font-medium">This could not be loaded</p>
      <p className="text-ink-soft">{messageOf(error)}</p>
      {retry && <Button onClick={retry}>Try again</Button>}
    </div>
  )
}

/** A message inside a form or screen. */
export function Notice({
  tone = 'caution',
  children,
  actions,
  className,
}: {
  tone?: 'caution' | 'danger' | 'info'
  children: ReactNode
  actions?: ReactNode
  className?: string
}) {
  const Icon = tone === 'info' ? Info : AlertTriangle
  return (
    <div
      role={tone === 'info' ? 'status' : 'alert'}
      className={cn(
        'flex flex-wrap items-start gap-x-4 gap-y-2 rounded border px-3 py-2',
        tone === 'caution' && 'border-caution/40 bg-caution-soft text-caution',
        tone === 'danger' && 'border-danger/50 bg-danger/10 text-negative',
        tone === 'info' && 'border-rule bg-band text-ink',
        className,
      )}
    >
      <div className="flex min-w-0 flex-1 basis-64 items-start gap-2">
        <Icon className="mt-0.5 size-4 shrink-0" aria-hidden />
        <div className="min-w-0">{children}</div>
      </div>
      {actions && <div className="flex flex-wrap gap-2 text-ink">{actions}</div>}
    </div>
  )
}

/** Standard wrapper: loading, then error, then content. */
export function QueryState<T>({
  query,
  children,
}: {
  query: { data: T | undefined; error: unknown; isPending: boolean; refetch: () => unknown }
  children: (data: T) => ReactNode
}) {
  if (query.data !== undefined) return <>{children(query.data)}</>
  if (query.isPending) return <Loading />
  return <ErrorState error={query.error} retry={() => void query.refetch()} />
}
