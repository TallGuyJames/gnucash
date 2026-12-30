import { accountsRoute } from '@/routes/accounts'
import { billRoute, billsRoute, invoiceRoute, invoicesRoute, newBillRoute, newInvoiceRoute } from '@/routes/documents'
import { historyRoute } from '@/routes/history'
import { overviewRoute } from '@/routes/overview'
import { customerRoute, customersRoute, vendorRoute, vendorsRoute } from '@/routes/owners'
import { newPaymentRoute, paymentRoute, paymentsRoute } from '@/routes/payments'
import { registerRoute } from '@/routes/register'
import { reportRoute, reportsRoute } from '@/routes/reports'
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
