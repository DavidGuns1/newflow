import { createServer } from 'node:http'
import type { AddressInfo } from 'node:net'
import { total } from './cart.ts'

const server = createServer((request, response) => {
  const asked = new URL(request.url ?? '/', 'http://localhost').searchParams
  response.end(String(total(asked.getAll('price').map(Number))))
})
server.listen(0, '127.0.0.1', () => {
  console.log((server.address() as AddressInfo).port)
})
