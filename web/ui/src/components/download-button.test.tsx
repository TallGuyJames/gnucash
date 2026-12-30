import { screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

import { CHECKING, Refuse, renderApp } from '@/test/app'

const CSV = `GET /accounts/${CHECKING.id}/register.csv`

it('says why a download was refused, and saves the file when it works', async () => {
  const saved: string[] = []
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    saved.push(this.download)
  })
  Object.assign(URL, { createObjectURL: () => 'blob:file', revokeObjectURL: () => {} })
  const { user, replies, calls } = renderApp(`/accounts/${CHECKING.id}`, {
    replies: { [CSV]: new Refuse(422, 'invalid', 'This is more than 50,000 rows. Choose a shorter period.', 'date_from') },
  })
  await user.click(await screen.findByRole('button', { name: 'Download CSV' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Choose a shorter period.')
  expect(saved).toEqual([])
  replies[CSV] = {}
  await user.click(screen.getByRole('button', { name: 'Download CSV' }))
  await waitFor(() => expect(saved).toEqual(['checking.csv']))
  expect(screen.queryByRole('alert')).toBeNull()
  expect(calls.filter((c) => c.path.endsWith('.csv'))).toHaveLength(2)
})
