import { defineConfig } from '@playwright/test'

const port = process.env.SHOP_PORT

export default defineConfig({
  testDir: 'e2e',
  projects: [{ name: 'one' }, { name: 'two' }],
  use: { baseURL: `http://127.0.0.1:${port}` },
  webServer: { command: `node src/server.js ${port}`, url: `http://127.0.0.1:${port}`, reuseExistingServer: !process.env.CI },
})
