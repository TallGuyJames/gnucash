import { createRoute, useRouter } from '@tanstack/react-router'
import { useState } from 'react'

import { rootRoute } from '@/app/root'
import { Page, Sheet } from '@/components/page'
import { Notice, QueryState } from '@/components/states'
import { emptyDraft, TransactionEditor } from '@/components/transaction-editor'
import { useMe, useTransaction } from '@/lib/queries'
import { useCan } from '@/lib/roles'

function useGoBack() {
  const router = useRouter()
  return () => {
    if (router.history.canGoBack()) router.history.back()
    else void router.navigate({ to: '/accounts' })
  }
}

export const newTransactionRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/transactions/new',
  component: function NewTransaction() {
    const canEdit = useCan('editor')
    const currency = useMe().data?.currency ?? 'USD'
    const [count, setCount] = useState(0)
    const goBack = useGoBack()
    return (
      <Page title="New transaction">
        {canEdit ? (
          <Sheet>
            {/* A fresh form after each save, ready for the next entry. */}
            <TransactionEditor key={count} start={emptyDraft(currency)} onSaved={() => setCount(count + 1)} onCancel={goBack} />
          </Sheet>
        ) : (
          <Notice tone="info">You can look at this book, but not change it. Ask an admin if you need to.</Notice>
        )}
      </Page>
    )
  },
})

export const transactionRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/transactions/$transactionId',
  component: function OneTransaction() {
    const { transactionId } = transactionRoute.useParams()
    const query = useTransaction(transactionId)
    const goBack = useGoBack()
    return (
      <Page title="Transaction">
        <Sheet>
          <QueryState query={query}>
            {(t) => <TransactionEditor key={t.id} transaction={t} onSaved={goBack} onDeleted={goBack} onCancel={goBack} />}
          </QueryState>
        </Sheet>
      </Page>
    )
  },
})
