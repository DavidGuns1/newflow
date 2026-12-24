import assert from 'node:assert/strict'
import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { total } from '../../src/cart.ts'
import { load, save } from '../../src/store.ts'

test('the prices in a file', () => {
  const file = join(mkdtempSync(join(tmpdir(), 'shop-')), 'prices.json')
  save(file, [60, 50])
  assert.ok(total(load(file)) >= 100)
})
