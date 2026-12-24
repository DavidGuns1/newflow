import { describe, expect, it, test } from 'vitest'
import { discount, total } from '../../src/cart'

describe('Корзина', () => {
  it('считает сумму', () => expect(total([{ price: 1 }, { price: 2 }])).toBe(3))
  it.skip('потом', () => {})
  describe('скидка', () => {
    it('считает сумму', () => expect(discount(200, 10)).toBe(180))
  })
})
test('one > two (a|b)', () => {})
