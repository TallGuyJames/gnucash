import * as Dialog from '@radix-ui/react-dialog'
import * as Menu from '@radix-ui/react-dropdown-menu'
import { Link, Outlet, useNavigate } from '@tanstack/react-router'
import { Check, ChevronsUpDown, Menu as MenuIcon, Plus, Search, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import { Empty, ErrorState, Loading, Notice } from '@/components/states'
import { Toaster } from '@/components/toast'
import { Button, Input } from '@/components/ui'
import { ApiError, useSignedOut } from '@/lib/api'
import { useShortcut } from '@/lib/hooks'
import { useMe } from '@/lib/queries'
import { atLeast } from '@/lib/roles'
import { applyAccent, applyTheme, themeChoice, type ThemeChoice } from '@/lib/theme'
import type { Me } from '@/lib/types'
import { NAV, type NavItem } from './nav'

const ROLE_LABEL = { viewer: 'Can view', editor: 'Can edit', admin: 'Admin' } as const

export function Shell() {
  const me = useMe()
  const accent = me.data?.accent
  useEffect(() => applyAccent(accent), [accent])

  if (me.isPending) return <Loading label="Opening the book" />
  if (!me.data && me.error instanceof ApiError && me.error.code === 'no_access') {
    return (
      <Empty title="You do not have access to this book">
        You are signed in, but nobody has added your email address yet. Ask an admin of this book to add you, then reload this page.
      </Empty>
    )
  }
  if (!me.data) {
    return (
      <>
        <ErrorState error={me.error} retry={() => void me.refetch()} />
        <SignInAgain />
      </>
    )
  }
  return (
    <>
      <SignedIn me={me.data} />
      <SignInAgain />
    </>
  )
}

/** Stays in view, over any open form, until a request gets through again. */
function SignInAgain() {
  if (!useSignedOut()) return null
  return (
    <div className="pointer-events-auto fixed inset-x-3 bottom-3 z-50 mx-auto max-w-2xl rounded bg-sheet shadow-lg">
      <Notice
        actions={
          <Button asChild size="sm">
            <a href="/" target="_blank" rel="noopener">
              Sign in again
            </a>
          </Button>
        }
      >
        You have been signed out. Sign in again in a new tab, then come back here. What you typed on this page is still here.
      </Notice>
    </div>
  )
}

function SignedIn({ me }: { me: Me }) {
  const [open, setOpen] = useState(false)
  const name = me.instance_name || 'Accounts'

  return (
    <div className="md:grid md:grid-cols-[13.5rem_minmax(0,1fr)]">
      <a href="#content" className="sr-only z-50 bg-sheet p-3 focus:not-sr-only focus:fixed focus:left-2 focus:top-2">
        Skip to content
      </a>

      {/* The spine of this company's book: name and colour stay in view on every screen. */}
      <header className="hidden bg-spine text-spine-ink md:block">
        <div className="sticky top-0 flex h-dvh flex-col border-l-4 border-accent">
          <Spine me={me} name={name} />
        </div>
      </header>

      <header className="sticky top-0 z-30 flex items-center gap-1 border-t-4 border-accent bg-spine px-1 text-spine-ink md:hidden">
        <Dialog.Root open={open} onOpenChange={setOpen}>
          <Dialog.Trigger asChild>
            <Button variant="quiet" size="icon" aria-label="Open menu" className="size-11 text-inherit hover:bg-spine-hover">
              <MenuIcon />
            </Button>
          </Dialog.Trigger>
          <Dialog.Portal>
            <Dialog.Overlay className="fixed inset-0 z-40 bg-black/45" />
            <Dialog.Content
              data-modal-open
              aria-describedby={undefined}
              className="fixed inset-y-0 left-0 z-40 flex w-72 max-w-[85vw] flex-col bg-spine text-spine-ink shadow-2xl"
            >
              <Dialog.Title className="sr-only">Menu</Dialog.Title>
              <Dialog.Close asChild>
                <Button variant="quiet" size="icon" aria-label="Close menu" className="absolute right-1 top-1 text-inherit hover:bg-transparent">
                  <X />
                </Button>
              </Dialog.Close>
              <Spine me={me} name={name} onNavigate={() => setOpen(false)} />
            </Dialog.Content>
          </Dialog.Portal>
        </Dialog.Root>
        <span className="line-clamp-2 min-w-0 flex-1 break-words font-semibold leading-tight">{name}</span>
        <Button asChild variant="quiet" size="icon" className="size-11 text-inherit hover:bg-transparent">
          <Link to="/search" search={{}} aria-label="Search">
            <Search />
          </Link>
        </Button>
        {atLeast(me.role, 'editor') && (
          <Button asChild variant="quiet" size="icon" className="size-11 text-inherit hover:bg-transparent">
            <Link to="/transactions/new" aria-label="New transaction">
              <Plus />
            </Link>
          </Button>
        )}
      </header>

      <main id="content" tabIndex={-1} className="min-w-0 outline-none">
        <Toolbar canEdit={atLeast(me.role, 'editor')} />
        <Outlet />
      </main>
      <Toaster />
    </div>
  )
}

function Spine({ me, name, onNavigate }: { me: Me; name: string; onNavigate?: () => void }) {
  const items = NAV.filter((item) => item.ready && atLeast(me.role, item.needs ?? 'viewer'))
  const groups = [...new Set(items.map((item) => item.group))]
  return (
    <>
      <p className="break-words px-4 pb-4 pr-10 pt-4 text-lg font-semibold leading-tight md:pr-4">{name}</p>
      <nav aria-label="Main" className="min-h-0 flex-1 space-y-4 overflow-y-auto px-2 pb-4">
        {groups.map((group) => (
          <div key={group}>
            {groups.length > 1 && group !== 'Books' && <p className="px-2 pb-1 text-sm font-medium">{group}</p>}
            <ul>
              {items
                .filter((item) => item.group === group)
                .map((item) => (
                  <li key={item.to}>
                    <NavLink item={item} onNavigate={onNavigate} />
                  </li>
                ))}
            </ul>
          </div>
        ))}
      </nav>
      <PersonMenu me={me} />
    </>
  )
}

function NavLink({ item, onNavigate }: { item: NavItem; onNavigate?: () => void }) {
  return (
    <Link
      // The menu is data, so paths are plain strings here. routes.ts keeps them real.
      to={item.to as '/'}
      onClick={onNavigate}
      activeOptions={{ exact: item.to === '/', includeSearch: false }}
      className="flex h-8 items-center gap-2.5 rounded px-2 outline-offset-[-2px] hover:bg-spine-hover focus-visible:outline-spine-ink pointer-coarse:h-11"
      activeProps={{ className: 'bg-spine-active font-semibold', 'aria-current': 'page' }}
    >
      <item.icon className="size-4 shrink-0" aria-hidden />
      {item.label}
    </Link>
  )
}

function PersonMenu({ me }: { me: Me }) {
  const [theme, setTheme] = useState<ThemeChoice>(themeChoice)
  const themes: [ThemeChoice, string][] = [
    ['system', 'Match this device'],
    ['light', 'Light'],
    ['dark', 'Dark'],
  ]
  return (
    <Menu.Root modal={false}>
      <Menu.Trigger className="flex items-center gap-2 border-t border-spine-active px-4 py-3 text-left outline-offset-[-2px] hover:bg-spine-hover focus-visible:outline-spine-ink">
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm">{me.email}</span>
          <span className="block text-sm">{ROLE_LABEL[me.role]}</span>
        </span>
        <ChevronsUpDown className="size-4 shrink-0" aria-hidden />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content side="top" align="start" sideOffset={4} className="z-50 min-w-48 rounded border border-rule-strong bg-sheet py-1 text-ink shadow-lg">
          <Menu.Label className="px-3 py-1 text-sm text-ink-soft">Appearance</Menu.Label>
          <Menu.RadioGroup
            value={theme}
            onValueChange={(value) => {
              setTheme(value as ThemeChoice)
              applyTheme(value as ThemeChoice)
            }}
          >
            {themes.map(([value, label]) => (
              <Menu.RadioItem key={value} value={value} className="flex cursor-pointer items-center gap-2 px-3 py-1.5 outline-none data-[highlighted]:bg-band">
                <span className="size-4">
                  <Menu.ItemIndicator>
                    <Check className="size-4" />
                  </Menu.ItemIndicator>
                </span>
                {label}
              </Menu.RadioItem>
            ))}
          </Menu.RadioGroup>
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  )
}

function Toolbar({ canEdit }: { canEdit: boolean }) {
  const navigate = useNavigate()
  const [text, setText] = useState('')
  const box = useRef<HTMLInputElement>(null)
  useShortcut('/', () => box.current?.focus())
  return (
    <div className="hidden items-center justify-between gap-4 border-b border-rule bg-sheet px-4 xl:px-6 py-2 md:flex">
      <form
        role="search"
        className="relative w-full max-w-md"
        onSubmit={(e) => {
          e.preventDefault()
          if (text.trim()) void navigate({ to: '/search', search: { text: text.trim() } })
          setText('')
        }}
      >
        <Search className="pointer-events-none absolute inset-y-0 left-2.5 my-auto size-4 text-ink-soft" aria-hidden />
        <Input
          ref={box}
          type="search"
          aria-label="Search transactions"
          placeholder="Search transactions (press /)"
          className="pl-8"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </form>
      {canEdit && (
        <Button asChild size="sm">
          <Link to="/transactions/new">
            <Plus aria-hidden />
            New transaction
          </Link>
        </Button>
      )}
    </div>
  )
}
