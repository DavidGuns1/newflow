import assert from 'node:assert/strict'
import { test } from 'node:test'
import { total } from '../../src/cart.ts'

test('total takes the prices', () => {
  assert.equal(total.length, 1)
})
