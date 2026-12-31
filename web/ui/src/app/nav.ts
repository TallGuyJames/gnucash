import {
  BookCopy, BookOpen, CalendarClock, ChartNoAxesColumn, CheckCheck, ClipboardList, Coins, FileInput, FileText, HandCoins, History, Home, Receipt,
  Search, Settings, Store, Target, TrendingUp, UserRound, Users, type LucideIcon,
} from 'lucide-react'

import type { Role } from '@/lib/types'

export type NavItem = {
  label: string
  to: string
  icon: LucideIcon
  group: 'Books' | 'Sales' | 'Purchases' | 'Planning' | 'Admin'
  /** Least role that can use the screen. Default: viewer. */
  needs?: Role
  /** Set to true in the same change that adds the route. Hidden until then. */
  ready: boolean
}

/** The whole menu, in order. A new screen needs a line here and a line in routes.ts. */
export const NAV: NavItem[] = [
  { label: 'Overview', to: '/', icon: Home, group: 'Books', ready: true },
  { label: 'Accounts', to: '/accounts', icon: BookOpen, group: 'Books', ready: true },
  { label: 'Search', to: '/search', icon: Search, group: 'Books', ready: true },
  { label: 'Reconcile', to: '/reconcile', icon: CheckCheck, group: 'Books', needs: 'editor', ready: true },
  { label: 'Import', to: '/import', icon: FileInput, group: 'Books', needs: 'editor', ready: true },
  { label: 'Reports', to: '/reports', icon: ChartNoAxesColumn, group: 'Books', ready: true },
  { label: 'Customers', to: '/customers', icon: UserRound, group: 'Sales', ready: true },
  { label: 'Quotes', to: '/quotes', icon: ClipboardList, group: 'Sales', ready: true },
  { label: 'Invoices', to: '/invoices', icon: FileText, group: 'Sales', ready: true },
  { label: 'Payments', to: '/payments', icon: HandCoins, group: 'Sales', ready: true },
  { label: 'Vendors', to: '/vendors', icon: Store, group: 'Purchases', ready: true },
  { label: 'Bills', to: '/bills', icon: Receipt, group: 'Purchases', ready: true },
  { label: 'Scheduled', to: '/scheduled', icon: CalendarClock, group: 'Planning', ready: true },
  { label: 'Budgets', to: '/budgets', icon: Target, group: 'Planning', ready: true },
  { label: 'Investments', to: '/investments', icon: TrendingUp, group: 'Planning', ready: true },
  { label: 'Prices', to: '/prices', icon: Coins, group: 'Planning', ready: true },
  { label: 'People', to: '/users', icon: Users, group: 'Admin', needs: 'admin', ready: true },
  { label: 'History', to: '/history', icon: History, group: 'Admin', needs: 'admin', ready: true },
  { label: 'Whole book', to: '/book-file', icon: BookCopy, group: 'Admin', needs: 'admin', ready: true },
  { label: 'Settings', to: '/settings', icon: Settings, group: 'Admin', needs: 'admin', ready: true },
]

