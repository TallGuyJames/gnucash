import * as Popover from '@radix-ui/react-popover'
import { forwardRef, useId, useMemo, useRef, useState } from 'react'

import { canPost, searchAccounts, typeInfo } from '@/lib/accounts'
import { cn } from '@/lib/cn'
import { useAccounts } from '@/lib/queries'
import type { Account } from '@/lib/types'
import { Input } from './ui'

const SHOWN = 40

type Props = {
  value: string | null
  onChange: (id: string | null) => void
  /** Which accounts to offer. By default, those that can be posted to by hand. Keep the function stable. */
  allow?: (account: Account) => boolean
  id?: string
  /** Id of the form this belongs to, when it is not inside it. */
  form?: string
  placeholder?: string
  disabled?: boolean
  className?: string
  'aria-label'?: string
  'aria-invalid'?: boolean
  'aria-describedby'?: string
}

/**
 * Type part of a name or code ("off sup" finds Expenses:Office:Supplies). Arrows move,
 * Enter or Tab takes the highlighted account, Escape puts the old one back.
 */
export const AccountPicker = forwardRef<HTMLInputElement, Props>(function AccountPicker(
  { value, onChange, allow = canPost, placeholder = 'Type an account', className, 'aria-invalid': invalid, ...rest },
  ref,
) {
  const { list, byId } = useAccounts()
  const listId = useId()
  // Null while nothing is being typed. Unmatched text stays here so it can be corrected.
  const [typed, setTyped] = useState<string | null>(null)
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0)
  const input = useRef<HTMLInputElement | null>(null)

  const chosen = value ? byId.get(value) : undefined
  const matches = useMemo(
    () => (open ? searchAccounts(list.filter((a) => a.type !== 'ROOT' && allow(a)), typed ?? '').slice(0, SHOWN) : []),
    [open, list, allow, typed],
  )

  const choose = (account: Account) => {
    onChange(account.id)
    setTyped(null)
    setOpen(false)
  }

  // Opened by a click, nothing is highlighted, so Enter cannot swap the account by accident.
  const show = (highlight: number) => {
    setActive(highlight)
    setOpen(true)
  }

  return (
    <Popover.Root open={open && matches.length > 0} onOpenChange={setOpen}>
      <Popover.Anchor asChild>
        <Input
          {...rest}
          ref={(node) => {
            input.current = node
            if (typeof ref === 'function') ref(node)
            else if (ref) ref.current = node
          }}
          role="combobox"
          aria-expanded={open && matches.length > 0}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={open && matches[active] ? `${listId}-${active}` : undefined}
          aria-invalid={invalid || (typed !== null && !open && typed.trim() !== '') || undefined}
          placeholder={placeholder}
          title={chosen?.full_name}
          className={cn('truncate', className)}
          value={typed ?? chosen?.full_name ?? ''}
          onFocus={(e) => e.target.select()}
          onClick={() => !open && show(typed ? 0 : -1)}
          onChange={(e) => {
            setTyped(e.target.value)
            setActive(0)
            setOpen(true)
          }}
          onKeyDown={(e) => {
            const picked = matches[active]
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
              e.preventDefault()
              if (!open) show(0)
              else if (matches.length) setActive((Math.max(active, e.key === 'ArrowDown' ? -1 : 0) + (e.key === 'ArrowDown' ? 1 : matches.length - 1)) % matches.length)
            } else if (e.key === 'Enter' && open && picked) {
              e.preventDefault()
              choose(picked)
            } else if (e.key === 'Escape' && (open || typed !== null)) {
              e.preventDefault()
              e.stopPropagation()
              setTyped(null)
              setOpen(false)
            }
          }}
          onBlur={() => {
            // Leaving the field takes the highlighted match, but only if something was typed.
            const picked = matches[active]
            if (typed !== null) {
              if (typed.trim() === '') {
                onChange(null)
                setTyped(null)
              } else if (picked) choose(picked)
              else onChange(null)
            }
            setOpen(false)
          }}
        />
      </Popover.Anchor>
      <Popover.Portal>
        <Popover.Content
          // Only a frame. The list inside is what a screen reader should announce.
          role="presentation"
          align="start"
          sideOffset={2}
          collisionPadding={8}
          onOpenAutoFocus={(e) => e.preventDefault()}
          onCloseAutoFocus={(e) => e.preventDefault()}
          onInteractOutside={(e) => {
            if (input.current?.contains(e.target as Node)) e.preventDefault()
          }}
          className="z-50 max-h-72 w-[max(var(--radix-popover-trigger-width),20rem)] max-w-[calc(100vw-1rem)] overflow-y-auto rounded border border-rule-strong bg-sheet py-1 shadow-lg"
        >
          <ul role="listbox" id={listId} aria-label="Accounts">
            {matches.map((account, index) => (
              <li
                key={account.id}
                id={`${listId}-${index}`}
                role="option"
                aria-selected={index === active}
                ref={index === active ? (node) => node?.scrollIntoView({ block: 'nearest' }) : undefined}
                // Before blur, so that the click lands on this row and not on the highlighted one.
                onPointerDown={(e) => {
                  e.preventDefault()
                  choose(account)
                }}
                onPointerMove={() => index !== active && setActive(index)}
                className={cn('flex cursor-pointer items-baseline gap-3 px-2.5 py-1.5 pointer-coarse:py-3', index === active && 'bg-accent text-accent-ink')}
              >
                <span className="min-w-0 flex-1 break-words">
                  {account.code && <span className="figures mr-1.5">{account.code}</span>}
                  {account.full_name}
                </span>
                <span className="text-xs opacity-80">{typeInfo(account.type).label}</span>
              </li>
            ))}
          </ul>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
})
