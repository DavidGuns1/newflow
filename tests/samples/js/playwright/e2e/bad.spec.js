import { expect, test } from '@playwright/test'
import { discount } from '../src/cart.js'

test('падает', () => {
  expect(discount(100, 10)).toBe(1)
})
test('only in one project', ({}, testInfo) => {
  expect(testInfo.project.name).toBe('one')
})
