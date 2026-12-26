import { existsSync } from 'node:fs';
import { defineConfig } from '@playwright/test';

// Browser tests against a throw-away database (vtu-backend/tests/e2e_server.py). Run: npm run test:e2e
// The database container must be running (./start.sh). Your own data is never used.
const venv = '../vtu-backend/.venv/bin/python';
const python = process.env.E2E_PYTHON || (existsSync(venv) ? venv : 'python3');

export default defineConfig({
  testDir: 'e2e',
  workers: 1,                       // the tests share one database
  timeout: 30_000,
  expect: { timeout: 8_000 },
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: { baseURL: 'http://localhost:5175', channel: process.env.CI ? undefined : 'chrome', trace: 'retain-on-failure', viewport: { width: 1280, height: 860 } },
  webServer: [
    { command: `${python} ../vtu-backend/tests/e2e_server.py`, url: 'http://127.0.0.1:8010/health', timeout: 60_000, reuseExistingServer: false },
    { command: 'npx vite --port 5175 --strictPort', url: 'http://localhost:5175', env: { VITE_API_BASE_URL: 'http://127.0.0.1:8010' }, reuseExistingServer: false },
  ],
});
