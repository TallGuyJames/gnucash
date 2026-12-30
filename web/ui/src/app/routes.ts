import { accountsRoute } from '@/routes/accounts'
import { bookFileRoute } from '@/routes/book-file'
import { historyRoute } from '@/routes/history'
import { importListRoute, importRoute } from '@/routes/import'
import { overviewRoute } from '@/routes/overview'
import { reconcileListRoute, reconcileRoute } from '@/routes/reconcile'
import { registerRoute } from '@/routes/register'
import { searchRoute } from '@/routes/search'
import { newTransactionRoute, transactionRoute } from '@/routes/transaction'
import { usersRoute } from '@/routes/users'
import { rootRoute } from './root'

/** Every screen. Add yours here, and its menu line in nav.ts. */
export const routeTree = rootRoute.addChildren([
  overviewRoute,
  accountsRoute,
  registerRoute,
  searchRoute,
  newTransactionRoute,
  transactionRoute,
  usersRoute,
  historyRoute,
  reconcileListRoute,
  reconcileRoute,
  importListRoute,
  importRoute,
  bookFileRoute,
])
