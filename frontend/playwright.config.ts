import { mkdirSync, mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { defineConfig, devices } from '@playwright/test';
import { adminStorage, BACKEND_DIR, BASE_URL, backendEnv, PORT } from './e2e/support';

/*
 * End-to-end tests against the real backend serving the production build (`npm run build` first).
 * Every run gets a fresh SQLite database and data directory; workers inherit the directory through
 * ASSETRA_E2E_DIR (support.ts reads it lazily). The suites share one instance and run in order: setup → login →
 * the app suites (admin, assets, bulk, connectors, import, isms, types; alphabetical, one worker).
 */
process.env['ASSETRA_E2E_DIR'] ??= mkdtempSync(join(tmpdir(), 'assetra-e2e-'));
mkdirSync(join(process.env['ASSETRA_E2E_DIR'], 'data'), { recursive: true });

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  forbidOnly: !!process.env['CI'],
  retries: 0,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: process.env['CI'] ? [['list'], ['html', { open: 'never' }]] : [['list']],
  use: {
    baseURL: BASE_URL,
    locale: 'en-US',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'setup',
      testMatch: /setup\.spec\.ts/,
      use: { ...devices['Desktop Chrome'] },
    },
    {
      name: 'login',
      testMatch: /login\.spec\.ts/,
      dependencies: ['setup'],
      use: { ...devices['Desktop Chrome'] },
    },
    {
      name: 'app',
      testMatch: /(admin|assets|bulk|connectors|import|isms|types)\.spec\.ts/,
      dependencies: ['login'],
      use: { ...devices['Desktop Chrome'], storageState: adminStorage() },
    },
  ],
  webServer: {
    command: `uv run assetra serve --port ${PORT}`,
    cwd: BACKEND_DIR,
    env: backendEnv(),
    url: `${BASE_URL}/healthz`,
    reuseExistingServer: false,
    timeout: 120_000,
    stdout: 'ignore',
    stderr: 'pipe',
  },
});
