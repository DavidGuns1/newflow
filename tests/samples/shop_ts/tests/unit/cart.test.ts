import { expect, test } from 'vitest'
import { total } from '../../src/cart.ts'

test('adds the prices', () => {
  expect(total([1, 2])).toBe(3)
})
