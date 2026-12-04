import { execFileSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { test as base, expect, Locator, Page } from '@playwright/test';
import { Secret, TOTP } from 'otpauth';

/**
 * Shared state of one e2e run. `playwright.config.ts` creates a fresh working directory per run
 * (database, data dir, state file) and passes it to the workers via `ASSETRA_E2E_DIR`.
 */
export const PORT = Number(process.env['E2E_PORT'] ?? 8000);
export const BASE_URL = `http://127.0.0.1:${PORT}`;
export const BACKEND_DIR = resolve(__dirname, '../../backend');
export const STATIC_DIR = resolve(__dirname, '../dist/assetra/browser');

export function workDir(): string {
  const dir = process.env['ASSETRA_E2E_DIR'];
  if (!dir) throw new Error('ASSETRA_E2E_DIR is not set; run the suite through playwright.config.ts');
  return dir;
}

/** Environment of the backend under test (server and CLI calls share database and data dir). */
export function backendEnv(): Record<string, string> {
  const dir = workDir();
  return {
    DATABASE_URL: `sqlite+aiosqlite:///${join(dir, 'assetra.db')}`,
    ASSETRA_DATA_DIR: join(dir, 'data'),
    ASSETRA_STATIC_DIR: STATIC_DIR,
    ASSETRA_BASE_URL: BASE_URL,
    ASSETRA_LOG_JSON: 'false',
  };
}

/** Browser storage of the admin session created by the setup wizard. */
export const adminStorage = () => join(workDir(), 'admin-storage.json');

/** The one-time setup token, as the operator would read it with `assetra setup-token`. */
export function setupToken(): string {
  const out = execFileSync('uv', ['run', '--quiet', 'assetra', 'setup-token'], {
    cwd: BACKEND_DIR,
    env: { ...process.env, ...backendEnv() },
    encoding: 'utf8',
  });
  const token = out.trim().split('\n').at(-1)?.trim();
  if (!token) throw new Error('assetra setup-token printed nothing');
  return token;
}

interface Account {
  username: string;
  displayName: string;
  password: string;
  totpSecret: string | null;
  /** TOTP time steps already used (the server accepts every code only once). */
  usedSteps: number[];
}

const accountFile = () => join(workDir(), 'admin-account.json');

/** Test credentials of this run: generated once, kept in the run's working directory only. */
export function account(): Account {
  if (existsSync(accountFile())) return JSON.parse(readFileSync(accountFile(), 'utf8')) as Account;
  const acc: Account = {
    username: 'e2e-admin',
    displayName: 'E2E Admin',
    password: `${randomBytes(18).toString('base64url')}-Aa1`,
    totpSecret: null,
    usedSteps: [],
  };
  saveAccount(acc);
  return acc;
}

export function saveAccount(acc: Account): void {
  writeFileSync(accountFile(), JSON.stringify(acc, null, 2), { mode: 0o600 });
}

/**
 * A TOTP code the server has not seen yet. The server accepts the current step ±1 and every
 * step once, so this uses the current or the next step and waits for a new one if both are used.
 */
export async function freshTotp(): Promise<string> {
  const acc = account();
  if (!acc.totpSecret) throw new Error('TOTP is not enrolled yet');
  const totp = new TOTP({ secret: Secret.fromBase32(acc.totpSecret), digits: 6, period: 30, algorithm: 'SHA1' });
  for (;;) {
    const now = Date.now();
    const step = Math.floor(now / 30_000);
    const free = [step, step + 1].find((s) => !acc.usedSteps.includes(s));
    if (free !== undefined) {
      acc.usedSteps = [...acc.usedSteps.filter((s) => s >= step - 2), free];
      saveAccount(acc);
      return totp.generate({ timestamp: free * 30_000 });
    }
    await new Promise((r) => setTimeout(r, (step + 1) * 30_000 - now + 200));
  }
}

/** Picks an option of a PrimeNG select (`p-select`) by its visible label. */
export async function chooseOption(page: Page, select: Locator, label: string | RegExp): Promise<void> {
  await select.click();
  const option = page.getByRole('option', { name: label }).first();
  await expect(option).toBeVisible();
  await option.click();
}

/** Signs in through the local login form. */
export async function login(page: Page): Promise<void> {
  const acc = account();
  await page.locator('#login-username').fill(acc.username);
  await page.locator('#login-password').fill(acc.password);
  await page.locator('#login-code').fill(await freshTotp());
  await page.getByTestId('login-submit').click();
}

/**
 * `test` with an automatic guard: a test fails when the page throws an uncaught error or the
 * browser reports a Content Security Policy violation (the app must run without inline scripts
 * or eval under the backend's CSP).
 */
export const test = base.extend<{ pageGuard: void }>({
  pageGuard: [
    async ({ page }, use) => {
      const problems: string[] = [];
      page.on('pageerror', (err) => problems.push(`page error: ${err.message}`));
      page.on('console', (msg) => {
        if (msg.type() === 'error' && /Content Security Policy|Refused to (execute|load|apply|evaluate)/i.test(msg.text())) {
          problems.push(`CSP: ${msg.text()}`);
        }
      });
      await use();
      expect(problems, 'page errors and CSP violations').toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };
