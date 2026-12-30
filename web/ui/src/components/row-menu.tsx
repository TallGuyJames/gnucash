import * as Menu from '@radix-ui/react-dropdown-menu'
import { Ellipsis } from 'lucide-react'
import type { ReactNode } from 'react'

import { cn } from '@/lib/cn'
import { Button } from './ui'

export type RowAction = { label: string; run: () => void; danger?: boolean }

/** The "..." menu at the end of a row. Pass null for actions that do not apply. */
export function RowMenu({ label, actions }: { label: string; actions: (RowAction | null)[] }): ReactNode {
  const shown = actions.filter((a) => a !== null)
  if (!shown.length) return null
  return (
    <Menu.Root modal={false}>
      <Menu.Trigger asChild>
        <Button variant="quiet" size="icon" className="-my-1 h-7" aria-label={label}>
          <Ellipsis />
        </Button>
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content align="end" className="z-30 min-w-44 rounded border border-rule-strong bg-sheet py-1 shadow-lg">
          {shown.map((action) => (
            <Menu.Item
              key={action.label}
              onSelect={action.run}
              className={cn(
                'cursor-pointer px-3 py-1.5 outline-none data-[highlighted]:bg-band pointer-coarse:py-3',
                action.danger && 'text-negative',
              )}
            >
              {action.label}
            </Menu.Item>
          ))}
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  )
}
