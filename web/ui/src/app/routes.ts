import { accountsRoute } from '@/routes/accounts'
import { budgetRoute, budgetsRoute } from '@/routes/budgets'
import { historyRoute } from '@/routes/history'
import { investmentsRoute } from '@/routes/investments'
import { overviewRoute } from '@/routes/overview'
import { pricesRoute } from '@/routes/prices'
import { registerRoute } from '@/routes/register'
import { scheduledRoute } from '@/routes/scheduled'
import { newScheduledRoute, scheduledEditRoute } from '@/routes/scheduled-edit'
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
  scheduledRoute,
  newScheduledRoute,
  scheduledEditRoute,
  budgetsRoute,
  budgetRoute,
  investmentsRoute,
  pricesRoute,
  usersRoute,
  historyRoute,
])
