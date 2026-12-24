import assert from 'node:assert/strict'
import { describe, it, test } from 'node:test'
import { discount, total } from '../../src/cart.js'

describe('Корзина', () => {
  it('считает сумму', () => assert.equal(total([{ price: 1 }, { price: 2 }]), 3))
  it.skip('потом', () => {})
  describe('скидка', () => {
    it('считает сумму', () => assert.equal(discount(200, 10), 180))
  })
})
test('one > two (a|b)', () => {})
