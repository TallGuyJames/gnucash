import { zodResolver } from '@hookform/resolvers/zod'
import { createRoute } from '@tanstack/react-router'
import { Plus } from 'lucide-react'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { z } from 'zod'

import { rootRoute } from '@/app/root'
import { DataTable } from '@/components/data-table'
import { ConfirmDialog, FormDialog } from '@/components/dialog'
import { Page, Sheet } from '@/components/page'
import { Notice, QueryState } from '@/components/states'
import { toast } from '@/components/toast'
import { Button, Field, Input, Select } from '@/components/ui'
import { api, ApiError, messageOf } from '@/lib/api'
import { useMe, useUsers, useWrite } from '@/lib/queries'
import { useCan } from '@/lib/roles'
import type { Role, User } from '@/lib/types'
import { outdatedMessage, useRefreshWhenOutdated } from '@/lib/use-refresh'

export const usersRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/users',
  component: function UsersPage() {
    return useCan('admin') ? <Users /> : <AdminsOnly title="People" />
  },
})

export function AdminsOnly({ title }: { title: string }) {
  return (
    <Page title={title}>
      <Notice tone="info">Only admins can see this.</Notice>
    </Page>
  )
}

const ROLES: [Role, string][] = [
  ['viewer', 'Can view'],
  ['editor', 'Can edit'],
  ['admin', 'Admin'],
]

function Users() {
  const users = useUsers()
  const me = useMe().data?.email
  const [adding, setAdding] = useState(false)
  const [leaving, setLeaving] = useState<User | null>(null)

  const refresh = useRefreshWhenOutdated()
  const change = useWrite((u: User) => api<User>('PATCH', `/users/${encodeURIComponent(u.email)}`, { body: { role: u.role } }), {
    onSuccess: (u) => toast(`${u.email} saved`),
    onError: refresh,
  })
  const remove = useWrite((u: User) => api<unknown>('DELETE', `/users/${encodeURIComponent(u.email)}`), {
    onSuccess: (_result, u) => (toast(`${u.email} removed`), setLeaving(null)),
    onError: refresh,
  })

  const email = (u: User) => (
    <span className="break-all">
      {u.email}
      {u.email === me && <span className="text-ink-soft"> (you)</span>}
    </span>
  )
  const role = (u: User) => (
    <Select className="w-32" aria-label={`Role for ${u.email}`} value={u.role} disabled={change.isPending} onChange={(e) => change.mutate({ ...u, role: e.target.value as Role })}>
      {ROLES.map(([value, label]) => (
        <option key={value} value={value}>
          {label}
        </option>
      ))}
    </Select>
  )
  const drop = (u: User) => (
    <Button size="sm" variant="quiet" aria-label={`Remove ${u.email}`} onClick={() => (remove.reset(), setLeaving(u))}>
      Remove
    </Button>
  )

  return (
    <Page
      title="People"
      actions={
        <Button variant="primary" onClick={() => setAdding(true)}>
          <Plus aria-hidden />
          Add person
        </Button>
      }
    >
      <div className="max-w-3xl space-y-3">
        <p className="px-4 text-ink-soft md:px-0">
          People who can edit may enter and change transactions and accounts. Admins can also add people and see the full history.
        </p>
        {change.error && <Notice tone="danger">{outdatedMessage(change.error)}</Notice>}
        <Sheet>
          <QueryState query={users}>
            {(list) => (
              <DataTable
                label="People with access"
                rows={list}
                rowKey={(u) => u.email}
                columns={[
                  { key: 'email', header: 'Email', className: 'w-full', cell: email },
                  { key: 'role', header: 'Access', cell: role },
                  { key: 'remove', header: <span className="sr-only">Remove</span>, align: 'right', cell: drop },
                ]}
                phone={(u) => (
                  <div className="space-y-2">
                    {email(u)}
                    <div className="flex items-center justify-between">
                      {role(u)}
                      {drop(u)}
                    </div>
                  </div>
                )}
              />
            )}
          </QueryState>
        </Sheet>
      </div>
      {adding && <AddPerson onClose={() => setAdding(false)} />}
      <ConfirmDialog
        open={leaving !== null}
        onClose={() => setLeaving(null)}
        title="Remove access?"
        description={leaving && `${leaving.email} will no longer be able to open this book. Everything they entered stays.`}
        confirmLabel="Remove access"
        busy={remove.isPending}
        error={outdatedMessage(remove.error)}
        onConfirm={() => leaving && remove.mutate(leaving)}
      />
    </Page>
  )
}

const person = z.object({ email: z.string().trim().email('Enter a full email address.'), role: z.enum(['viewer', 'editor', 'admin']) })

function AddPerson({ onClose }: { onClose: () => void }) {
  const form = useForm<z.infer<typeof person>>({ resolver: zodResolver(person), defaultValues: { email: '', role: 'viewer' } })
  const add = useWrite((body: z.infer<typeof person>) => api<User>('POST', '/users', { body }), {
    onSuccess: (u) => (toast(`${u.email} added`), onClose()),
    onError: (error) => {
      if (error instanceof ApiError && error.field === 'email') form.setError('email', { message: error.message }, { shouldFocus: true })
    },
  })
  const onField = add.error instanceof ApiError && add.error.field === 'email'
  return (
    <FormDialog
      open
      onClose={onClose}
      title="Add person"
      submitLabel="Add person"
      busy={add.isPending}
      error={add.error && !onField ? messageOf(add.error) : undefined}
      onSubmit={() => void form.handleSubmit((values) => add.mutate(values))()}
    >
      <Field label="Email" error={form.formState.errors.email?.message} hint="The address they sign in with.">
        <Input type="email" autoFocus {...form.register('email')} />
      </Field>
      <Field label="Access">
        <Select {...form.register('role')}>
          {ROLES.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </Select>
      </Field>
    </FormDialog>
  )
}
