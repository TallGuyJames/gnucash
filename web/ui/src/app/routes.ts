import { accountsRoute } from '@/routes/accounts'
import { billRoute, billsRoute, invoiceRoute, invoicesRoute, newBillRoute, newInvoiceRoute } from '@/routes/documents'
import { budgetRoute, budgetsRoute } from '@/routes/budgets'
import { historyRoute } from '@/routes/history'
import { investmentsRoute } from '@/routes/investments'
import { overviewRoute } from '@/routes/overview'
import { customerRoute, customersRoute, vendorRoute, vendorsRoute } from '@/routes/owners'
import { newPaymentRoute, paymentRoute, paymentsRoute } from '@/routes/payments'
import { pricesRoute } from '@/routes/prices'
import { registerRoute } from '@/routes/register'
import { reportRoute, reportsRoute } from '@/routes/reports'
import { scheduledRoute } from '@/routes/scheduled'
import { newScheduledRoute, scheduledEditRoute } from '@/routes/scheduled-edit'
import { searchRoute } from '@/routes/search'
import { settingsRoute } from '@/routes/settings'
import { setupRoute } from '@/routes/setup'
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
  reportsRoute,
  reportRoute,
  settingsRoute,
  setupRoute,
  customersRoute,
  customerRoute,
  vendorsRoute,
  vendorRoute,
  invoicesRoute,
  newInvoiceRoute,
  invoiceRoute,
  billsRoute,
  newBillRoute,
  billRoute,
  paymentsRoute,
  newPaymentRoute,
  paymentRoute,
])
