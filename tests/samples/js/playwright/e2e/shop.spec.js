import { execFileSync } from 'node:child_process'
import { expect, test } from '@playwright/test'

test.describe('Магазин', () => {
  test('отвечает (сразу)', async ({ request }) => {
    const answer = await request.get('/')
    expect(await answer.text()).toBe('5')
  })
  test('the tool', { tag: '@slow' }, () => {
    expect(String(execFileSync(process.execPath, ['src/tool.js', '7']))).toContain('14')
  })
  test.skip('потом', () => {})
  test('fails as expected', () => {
    test.fail()
    expect(1).toBe(2)
  })
})
