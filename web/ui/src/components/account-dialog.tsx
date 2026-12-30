import { zodResolver } from '@hookform/resolvers/zod'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { z } from 'zod'

import { canSitUnder, isSecurityType, PICKABLE_TYPES, typeInfo, unitName, withDescendants } from '@/lib/accounts'
import { api, ApiError, isStale, messageOf, useRequestId } from '@/lib/api'
import { patch } from '@/lib/landed'
import { useAccounts, useMe, useWrite } from '@/lib/queries'
import type { Account } from '@/lib/types'
import { AccountPicker } from './account-picker'
import { FormDialog } from './dialog'
import { StaleNotice } from './stale'
import { toast } from './toast'
import { Checkbox, Field, Input, Select } from './ui'

const schema = z.object({
  name: z.string().trim().min(1, 'Enter a name.').max(200, 'Use a shorter name.'),
  type: z.enum(PICKABLE_TYPES as [string, ...string[]]),
  parent_id: z.string().nullable(),
  currency: z.string().trim(),
  code: z.string().trim(),
  description: z.string().trim(),
  placeholder: z.boolean(),
  hidden: z.boolean(),
})
type Values = z.infer<typeof schema>

const valuesFrom = (a: Account): Values => ({
  name: a.name,
  type: a.type,
  parent_id: a.parent_id,
  currency: a.currency,
  code: a.code,
  description: a.description,
  placeholder: a.placeholder,
  hidden: a.hidden,
})

/** Create, edit and move an account. Mount it only while it is open. */
export function AccountDialog({ account, parent, onClose }: { account?: Account; parent?: Account; onClose: () => void }) {
  const { list, byId } = useAccounts()
  const book = useMe().data?.currency ?? undefined
  const requestId = useRequestId()
  const [base, setBase] = useState(account)
  const [stale, setStale] = useState(false)

  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: account
      ? valuesFrom(account)
      : {
          name: '', type: parent?.type ?? 'EXPENSE', parent_id: parent?.id ?? null, currency: '', code: '', description: '',
          placeholder: false, hidden: false,
        },
  })
  const { errors } = form.formState
  const type = form.watch('type') as Account['type']
  const parentId = form.watch('parent_id')
  const parentCurrency = parentId ? byId.get(parentId)?.currency : undefined
  const inherited = parentCurrency && !parentCurrency.includes('::') ? parentCurrency : book

  const save = useWrite(
    (values: Values) => {
      if (base) {
        const before = valuesFrom(base)
        const changed = Object.fromEntries(Object.entries(values).filter(([k, v]) => before[k as keyof Values] !== v))
        return patch<Account>(`/accounts/${base.id}`, base.version, changed)
      }
      // Left out, the engine takes the parent's currency, or the book's.
      const body = { ...values, currency: values.currency.toUpperCase() || undefined }
      return api<Account>('POST', '/accounts', { body: { ...body, request_id: requestId.idFor(body) } })
    },
    {
      onSuccess: (saved) => {
        requestId.done()
        toast(base ? `${saved.name} saved` : `${saved.name} added`)
        onClose()
      },
      onError: (error) => {
        if (isStale(error)) setStale(true)
        else if (error instanceof ApiError && error.field && error.field in form.getValues()) {
          form.setError(error.field as keyof Values, { message: error.message }, { shouldFocus: true })
        }
      },
    },
  )

  const onField = save.error instanceof ApiError && save.error.field && save.error.field in form.getValues()
  const banned = base ? withDescendants(base.id, list) : new Set<string>()

  return (
    <FormDialog
      open
      onClose={onClose}
      title={base ? `Edit ${base.name}` : 'New account'}
      submitLabel={base ? 'Save changes' : 'Create account'}
      busy={save.isPending}
      onSubmit={() => !stale && void form.handleSubmit((values) => save.mutate(values))()}
      error={
        stale && base ? (
          <StaleNotice
            load={() => api<Account>('GET', `/accounts/${base.id}`)}
            show={(theirs) => (
              <p>
                {theirs.full_name}, {typeInfo(theirs.type).label}
                {theirs.code && `, code ${theirs.code}`}
                {theirs.hidden && ', hidden'}
                {theirs.description && <span className="block text-ink-soft">{theirs.description}</span>}
              </p>
            )}
            onUseTheirs={(theirs) => {
              setBase(theirs)
              form.reset(valuesFrom(theirs))
              setStale(false)
            }}
            onKeepMine={(theirs) => {
              setBase(theirs)
              setStale(false)
            }}
          />
        ) : save.error && !onField && !isStale(save.error) ? (
          messageOf(save.error)
        ) : undefined
      }
    >
      <Field label="Name" error={errors.name?.message}>
        <Input {...form.register('name')} autoFocus />
      </Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Type" error={errors.type?.message}>
          <Select {...form.register('type')}>
            {base && !(PICKABLE_TYPES as string[]).includes(base.type) && <option value={base.type}>{typeInfo(base.type).label}</option>}
            {PICKABLE_TYPES.map((t) => (
              <option key={t} value={t}>
                {typeInfo(t).label}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Code" error={errors.code?.message}>
          <Input {...form.register('code')} />
        </Field>
      </div>
      <Field label="Inside" error={errors.parent_id?.message} hint="Leave empty to put it at the top level.">
        <AccountPicker
          placeholder="Top level"
          value={parentId}
          onChange={(id) => form.setValue('parent_id', id, { shouldDirty: true })}
          allow={(a) => canSitUnder(type, a.type) && !banned.has(a.id)}
        />
      </Field>
      <Field label="Description" error={errors.description?.message}>
        <Input {...form.register('description')} />
      </Field>
      {(!base || base.currency !== book) && (
        <Field
          label={isSecurityType(type) ? 'Security' : 'Currency'}
          error={errors.currency?.message}
          hint={isSecurityType(type) ? 'Exchange and symbol, such as NASDAQ::ACME.' : base ? undefined : `Leave empty for ${inherited ? unitName(inherited) : 'the main currency'}.`}
        >
          <Input {...form.register('currency')} className="uppercase" />
        </Field>
      )}
      <div className="space-y-2">
        <Checkbox {...form.register('placeholder')} label="Only groups other accounts" hint="Nothing can be entered in it directly." />
        <Checkbox {...form.register('hidden')} label="Hidden" hint="Keeps its history, but stays out of lists." />
      </div>
    </FormDialog>
  )
}
