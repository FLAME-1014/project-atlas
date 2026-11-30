import { defineConfig, devices } from '@playwright/test'
import { resolve } from 'node:path'
import { randomUUID } from 'node:crypto'

export default defineConfig({
  testDir: './tests',
  timeout: 30_000,
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 2 : 0,
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:18765',
    trace: 'on-first-retry',
  },
  webServer: {
    cwd: resolve('../backend'),
    command: `"${resolve('../backend/.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')}" -m uvicorn atlas.api:create_app --factory --host 127.0.0.1 --port 18765`,
    env: { ATLAS_DB: resolve(`../.cache/ui-${randomUUID()}.sqlite3`) },
    url: 'http://127.0.0.1:18765/healthz',
    reuseExistingServer: false,
    timeout: 30_000,
  },
  projects: [
    { name: 'desktop', use: { ...devices['Desktop Chrome'], channel: 'chrome' } },
    { name: 'mobile', use: { channel: 'chrome', viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true } },
  ],
})
