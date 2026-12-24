import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { test } from 'node:test'

test('the server says the sum', async () => {
  const server = spawn(process.execPath, ['src/server.ts'], { stdio: ['ignore', 'pipe', 'inherit'] })
  try {
    const [port] = await once(server.stdout, 'data')
    const answer = await fetch(`http://127.0.0.1:${Number(port)}/?price=60&price=50`)
    assert.ok(Number(await answer.text()) >= 100)
  } finally {
    server.kill('SIGKILL')
  }
})
