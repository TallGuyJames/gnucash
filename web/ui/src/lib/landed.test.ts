import { expect, it } from 'vitest'

import { holds } from './landed'

const saved = {
  id: 'i1', reference: 'PO 7', number: '0010', total: '121.78', version: 'd2',
  lines: [{ id: 'l1', description: 'Menus', quantity: '10', price: '12.50', tax: '9.28' }, { id: 'l2', description: 'Cards', quantity: '1', price: '3.00', tax: '0.00' }],
}

it('sees a saved change, however the server writes the numbers', () => {
  expect(holds(saved, { reference: 'PO 7', lines: [{ id: 'l1', description: 'Menus', quantity: '10.0', price: '12.5' }, { description: 'Cards', price: '3' }] })).toBe(true)
  expect(holds(saved, { reference: 'PO 7', notes: undefined })).toBe(true)
})

it('is not fooled by a difference anywhere', () => {
  expect(holds(saved, { reference: 'PO 8' })).toBe(false)
  // Text that looks like a number is still text.
  expect(holds(saved, { number: '10' })).toBe(false)
  expect(holds(saved, { lines: [{ id: 'l1', price: '12.50' }] })).toBe(false)
  expect(holds(saved, { lines: [{ id: 'l1', price: '12.51' }, { id: 'l2' }] })).toBe(false)
  // One saved line cannot stand for two that were sent.
  expect(holds(saved, { lines: [{ description: 'Cards' }, { description: 'Cards' }] })).toBe(false)
  expect(holds(saved, { terms_id: null })).toBe(false)
})
