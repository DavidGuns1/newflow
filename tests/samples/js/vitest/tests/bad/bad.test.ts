import { describe, expect, it, test } from 'vitest'
import { discount, total } from '../../src/cart'

describe('Корзина', () => {
  it('падает', () => {
    expect(total([])).toBe(1)
  })
  it.todo('когда-нибудь')
  it.each([[1], [2]])('номер %i', (number) => expect(number).toBe(1))
})
test('throws', () => {
  discount(1, 101)
})
