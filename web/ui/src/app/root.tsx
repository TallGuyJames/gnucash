import { createRootRoute, Link } from '@tanstack/react-router'

import { Page } from '@/components/page'
import { Empty, ErrorState } from '@/components/states'
import { Button } from '@/components/ui'
import { Shell } from './shell'

// On its own, so that every route file can import it without a circle.
export const rootRoute = createRootRoute({
  component: Shell,
  notFoundComponent: () => (
    <Page title="Page not found">
      <Empty
        title="There is nothing at this address"
        action={
          <Button asChild>
            <Link to="/">Go to the overview</Link>
          </Button>
        }
      />
    </Page>
  ),
  errorComponent: ({ error, reset }) => <ErrorState error={error} retry={reset} />,
})
