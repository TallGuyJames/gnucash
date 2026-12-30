import { createRoute, Link } from '@tanstack/react-router'

import { rootRoute } from '@/app/root'
import { ClosedThrough } from '@/components/closed-through'
import { CompanyForm } from '@/components/company-form'
import { DefaultNote } from '@/components/default-note'
import { Logo } from '@/components/logo'
import { Page, Sheet } from '@/components/page'
import { QueryState } from '@/components/states'
import { TermsAndTaxes } from '@/components/terms-tax'
import { Button } from '@/components/ui'
import { useMe, useSettings, useUsers } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import { AdminsOnly } from './users'

export const settingsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings',
  component: function SettingsPage() {
    return useCan('admin') ? <Settings /> : <AdminsOnly title="Settings" />
  },
})

function Settings() {
  const settings = useSettings()
  const users = useUsers()
  const me = useMe().data
  const count = users.data?.length
  return (
    <Page title="Settings">
      <div className="space-y-6">
        <section>
          <h2 className="px-4 pb-2 font-semibold md:px-0">Company</h2>
          <Sheet>
            {/* Not remounted on a refresh, so typed text stays. A newer version shows up as a clash on saving. */}
            <QueryState query={settings}>{(data) => <CompanyForm settings={data} />}</QueryState>
          </Sheet>
          <p className="px-4 pt-2 text-ink-soft md:px-0">
            The name and colour in the menu ({me?.instance_name}) are set on the server, not here. The main currency is {me?.currency ?? 'not known yet'}.
          </p>
        </section>
        <section>
          <h2 className="px-4 pb-2 font-semibold md:px-0">Logo</h2>
          <Sheet>
            <Logo />
          </Sheet>
        </section>
        {settings.data && (
          <section>
            <h2 className="px-4 pb-2 font-semibold md:px-0">Note on new invoices</h2>
            <Sheet>
              <DefaultNote settings={settings.data} />
            </Sheet>
          </section>
        )}
        {settings.data?.closed_through !== undefined && (
          <section>
            <h2 className="px-4 pb-2 font-semibold md:px-0">Closed periods</h2>
            <Sheet>
              <ClosedThrough settings={{ ...settings.data, closed_through: settings.data.closed_through }} />
            </Sheet>
          </section>
        )}
        <section>
          <h2 className="px-4 pb-2 font-semibold md:px-0">First-time setup</h2>
          <Sheet className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
            <p>Starter accounts and opening balances. Go back to what you skipped.</p>
            <Button asChild>
              <Link to="/setup">Open setup</Link>
            </Button>
          </Sheet>
        </section>
        <TermsAndTaxes />
        <section>
          <h2 className="px-4 pb-2 font-semibold md:px-0">People</h2>
          <Sheet className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
            <p>{count === undefined ? 'Who can open this book, and what they may do.' : `${count} ${count === 1 ? 'person has' : 'people have'} access to this book.`}</p>
            <Button asChild>
              <Link to="/users">Manage people</Link>
            </Button>
          </Sheet>
        </section>
      </div>
    </Page>
  )
}
