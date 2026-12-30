import { createRootRoute, Link } from '@tanstack/react-router'

import { Empty, ErrorState } from '@/components/states'
import { Button } from '@/components/ui'
import { Shell } from './shell'

// On its own, so that every route file can import it without a circle.
export const rootRoute = createRootRoute({
  component: Shell,
  notFoundComponent: () => (
    <Empty
      title="There is nothing at this address"
      action={
        <Button asChild>
          <Link to="/">Go to the overview</Link>
        </Button>
      }
    />
  ),
  errorComponent: ({ error, reset }) => <ErrorState error={error} retry={reset} />,
})
