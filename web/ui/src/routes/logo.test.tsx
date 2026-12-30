import { screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'

import { Refuse, renderApp } from '@/test/app'

const COMPANY = { name: 'Example Trading', address: '', contact: '', phone: '', fax: '', email: '', website: '', tax_id: '' }
const NONE = { items: [], next_cursor: null }
const settings = (replies: Record<string, unknown> = {}) =>
  renderApp('/settings', {
    role: 'admin',
    replies: { 'GET /settings': { company: COMPANY, fiscal_year_start: '01-01', version: 's1' }, 'GET /users': NONE, 'GET /terms': NONE, 'GET /tax_tables': NONE, ...replies },
  })
const picture = (bytes = 10) => new File([new Uint8Array(bytes)], 'logo.png', { type: 'image/png' })

beforeEach(() => {
  // jsdom has neither.
  URL.createObjectURL = vi.fn(() => 'blob:logo')
  URL.revokeObjectURL = vi.fn()
})

it('adds a logo, sent as the file itself, and removes it after asking', async () => {
  const { user, replies, writes } = settings()
  replies['PUT /settings/logo'] = () => {
    replies['GET /settings/logo'] = picture()
    return { width: 10, height: 10, bytes: 10 }
  }
  replies['DELETE /settings/logo'] = () => {
    delete replies['GET /settings/logo']
    return { deleted: true }
  }
  expect(await screen.findByRole('button', { name: 'Add logo' })).toBeVisible()
  const file = picture()
  await user.upload(screen.getByLabelText('Logo file'), file)
  expect(await screen.findByRole('img', { name: 'Your logo' })).toHaveAttribute('src', 'blob:logo')
  expect(writes()[0]!.body.file).toBe(file)

  await user.click(screen.getByRole('button', { name: 'Remove logo' }))
  expect(writes()).toHaveLength(1)
  await user.click(await screen.findByRole('button', { name: 'Remove logo' }))
  expect(await screen.findByRole('button', { name: 'Add logo' })).toBeVisible()
  expect(screen.queryByRole('img', { name: 'Your logo' })).toBeNull()
})

it('says why a picture was refused, and does not send one that is too large', async () => {
  const { user, writes } = settings({ 'PUT /settings/logo': new Refuse(422, 'invalid', 'Choose a PNG or JPEG picture of ordinary size.', 'file') })
  await user.upload(await screen.findByLabelText('Logo file'), picture())
  expect(await screen.findByText('Choose a PNG or JPEG picture of ordinary size.')).toBeVisible()
  await user.upload(screen.getByLabelText('Logo file'), picture(2 * 1024 * 1024 + 1))
  expect(await screen.findByText('Choose a picture smaller than 2 MB.')).toBeVisible()
  await waitFor(() => expect(screen.queryByText('Choose a PNG or JPEG picture of ordinary size.')).toBeNull())
  expect(writes()).toHaveLength(1)
})
