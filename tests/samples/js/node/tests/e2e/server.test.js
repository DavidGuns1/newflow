import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { once } from 'node:events'
import { test } from 'node:test'

test('the server is stopped by force right after its answer', async () => {
  const server = spawn(process.execPath, ['src/server.js'], { stdio: ['ignore', 'pipe', 'ignore'] })
  const [address] = await once(server.stdout, 'data')
  const answer = await fetch(String(address))
  assert.equal(await answer.text(), '5')
  server.kill('SIGKILL')
})

test('the tool runs in another folder', () => {
  assert.match(String(execFileSync(process.execPath, ['../src/tool.js', '7'], { cwd: 'tests' })), /^14\b/)
})
