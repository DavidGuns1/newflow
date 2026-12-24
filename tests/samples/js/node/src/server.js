import { createServer } from 'node:http'
import { total } from './cart.js'

const server = createServer((request, response) => {
  if (request.url === '/never') {
    response.end('never')
    return
  }
  response.end(String(total([{ price: 2 }, { price: 3 }])))
})
server.listen(Number(process.argv[2] ?? 0), '127.0.0.1', () => {
  console.log(`http://127.0.0.1:${server.address().port}`)
})
