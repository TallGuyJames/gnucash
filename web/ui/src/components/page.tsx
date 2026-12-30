import type { ReactNode } from 'react'

import { cn } from '@/lib/cn'
import { useTitle } from '@/lib/hooks'
import { useMe } from '@/lib/queries'
import { Button } from './ui'

/** One screen: heading, actions on the right, then a sheet of paper with the content. */
export function Page({
  title,
  above,
  aside,
  actions,
  children,
}: {
  title: string
  /** A link back, or a small line of context. */
  above?: ReactNode
  /** Next to the title, such as a balance. */
  aside?: ReactNode
  actions?: ReactNode
  children: ReactNode
}) {
  useTitle(title, useMe().data?.instance_name)
  return (
    <div className="mx-auto w-full max-w-[90rem] pb-10 md:px-4 xl:px-6">
      <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3 px-4 pb-3 pt-4 md:px-0">
        <div className="min-w-0">
          {above && <div className="text-sm text-ink-soft [&_a]:underline [&_a]:underline-offset-2">{above}</div>}
          <div className="flex flex-wrap items-baseline gap-x-5">
            <h1 tabIndex={-1} className="text-xl font-semibold outline-none">{title}</h1>
            {aside}
          </div>
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </header>
      {children}
    </div>
  )
}

export function Sheet({ children, className }: { children: ReactNode; className?: string }) {
  return <section className={cn('border-y border-rule bg-sheet md:rounded md:border-x', className)}>{children}</section>
}

export function ShowMore({
  query,
  label = 'Show more',
}: {
  query: { hasNextPage: boolean; isFetchingNextPage: boolean; fetchNextPage: () => unknown }
  label?: string
}) {
  if (!query.hasNextPage) return null
  return (
    <div className="px-4 py-3">
      <Button busy={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
        {label}
      </Button>
    </div>
  )
}
