import { screen, waitFor } from '@testing-library/react'
import { expect, it } from 'vitest'

import { PAPER, Refuse, renderApp } from '@/test/app'

const FILE = { id: 7, name: 'Receipt.pdf', size: 250_000, at: '2026-03-03T10:00:00.000Z', email: 'pat@example.com' }
const page = (...items: unknown[]) => ({ items, next_cursor: null })
const pdf = (name: string, bytes = 10) => new File([new Uint8Array(bytes)], name, { type: 'application/pdf' })
const open = (replies: Record<string, unknown> = {}, role: 'viewer' | 'editor' = 'editor') => renderApp(`/transactions/${PAPER.id}`, { role, replies })

it('adds several files to a transaction and removes one after asking', async () => {
  const { user, replies, writes } = open()
  replies['POST /attachments'] = () => ((replies['GET /attachments'] = page(FILE)), FILE)
  replies['DELETE /attachments/7'] = () => ((replies['GET /attachments'] = page()), { deleted: true })
  expect(await screen.findByText(/No files yet/)).toBeVisible()
  const chosen = [pdf('Receipt.pdf'), pdf('Photo.jpg')]
  await user.upload(screen.getByLabelText('Files to add'), chosen)
  const link = await screen.findByRole('link', { name: 'Receipt.pdf' })
  expect(link).toHaveAttribute('href', '/api/v1/attachments/7/file')
  await waitFor(() => expect(writes()).toHaveLength(2))
  expect(writes().map((w) => [w.body.file, Object.fromEntries(w.params)])).toEqual(
    chosen.map((file) => [file, { kind: 'transaction', object_id: PAPER.id, name: file.name }]),
  )
  await user.click(screen.getByRole('button', { name: 'Remove Receipt.pdf' }))
  expect(writes()).toHaveLength(2)
  await user.click(await screen.findByRole('button', { name: 'Remove file' }))
  expect(await screen.findByText(/No files yet/)).toBeVisible()
})

it('keeps what was typed while a file is added', async () => {
  const { user } = open({ 'POST /attachments': FILE })
  const notes = await screen.findByLabelText('Notes')
  await user.type(notes, 'half written')
  await user.upload(screen.getByLabelText('Files to add'), pdf('Receipt.pdf'))
  expect(await screen.findByText('File added')).toBeVisible()
  expect(notes).toHaveValue('half written')
})

it('says which file was refused, and sends none that is too large', async () => {
  const { user, writes } = open({ 'POST /attachments': new Refuse(503, 'unavailable', 'The server is almost out of disk space.') })
  const input = await screen.findByLabelText('Files to add')
  await user.upload(input, [pdf('ok.pdf'), pdf('big.pdf', 20 * 1024 * 1024 + 1)])
  expect(await screen.findByText('big.pdf is larger than 20 MB. Nothing was added.')).toBeVisible()
  expect(writes()).toHaveLength(0)
  await user.upload(input, pdf('ok.pdf'))
  expect(await screen.findByText('ok.pdf: The server is almost out of disk space.')).toBeVisible()
})

it('lets a viewer open files but not change them', async () => {
  open({ 'GET /attachments': page(FILE) }, 'viewer')
  expect(await screen.findByRole('link', { name: 'Receipt.pdf' })).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Add files' })).toBeNull()
  expect(screen.queryByRole('button', { name: /^Remove/ })).toBeNull()
})
