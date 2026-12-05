import { execFileSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { APIResponse, test as base, expect, Locator, Page } from '@playwright/test';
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

export interface Account {
  /** Key of the account file in the run directory (`admin`, `second`, ...). */
  key?: string;
  username: string;
  displayName: string;
  password: string;
  totpSecret: string | null;
  /** TOTP time steps already used (the server accepts every code only once). */
  usedSteps: number[];
}

const accountFile = (key = 'admin') => join(workDir(), `${key}-account.json`);

/** Test credentials of this run: generated once, kept in the run's working directory only. */
export function account(): Account {
  if (existsSync(accountFile())) return JSON.parse(readFileSync(accountFile(), 'utf8')) as Account;
  const acc: Account = {
    key: 'admin',
    username: 'e2e-admin',
    displayName: 'E2E Admin',
    password: newPassword(),
    totpSecret: null,
    usedSteps: [],
  };
  saveAccount(acc);
  return acc;
}

function newPassword(): string {
  return `${randomBytes(18).toString('base64url')}-Aa1`;
}

export function saveAccount(acc: Account): void {
  writeFileSync(accountFile(acc.key), JSON.stringify(acc, null, 2), { mode: 0o600 });
}

function reload(acc: Account): Account {
  const file = accountFile(acc.key);
  return existsSync(file) ? (JSON.parse(readFileSync(file, 'utf8')) as Account) : acc;
}

/**
 * A second local administrator of this run (created once with the operator CLI
 * `assetra create-break-glass`, the documented way to add local accounts). Used where two people are
 * needed, e.g. four-eyes approvals.
 */
export function secondAccount(): Account {
  const file = accountFile('second');
  if (existsSync(file)) return JSON.parse(readFileSync(file, 'utf8')) as Account;
  const acc: Account = {
    key: 'second',
    username: 'e2e-ciso',
    displayName: 'E2E CISO',
    password: newPassword(),
    totpSecret: null,
    usedSteps: [],
  };
  const out = execFileSync(
    'uv',
    ['run', '--quiet', 'assetra', 'create-break-glass', '--username', acc.username, '--display-name', acc.displayName, '--password-stdin'],
    { cwd: BACKEND_DIR, env: { ...process.env, ...backendEnv() }, input: `${acc.password}\n`, encoding: 'utf8' },
  );
  const secret = /TOTP secret:\s*([A-Z2-7]+=*)/.exec(out)?.[1];
  if (!secret) throw new Error(`create-break-glass printed no TOTP secret: ${out}`);
  acc.totpSecret = secret;
  saveAccount(acc);
  return acc;
}

/**
 * A TOTP code the server has not seen yet. The server accepts the current step ±1 and every
 * step once, so this uses the current or the next step and waits for a new one if both are used.
 */
export async function freshTotp(who: Account = account()): Promise<string> {
  const acc = reload(who);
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
export async function login(page: Page, acc: Account = account()): Promise<void> {
  await page.locator('#login-username').fill(acc.username);
  await page.locator('#login-password').fill(acc.password);
  await page.locator('#login-code').fill(await freshTotp(acc));
  await page.getByTestId('login-submit').click();
}

/**
 * JSON API call with the page's session cookie and the CSRF header (as the Angular app sends it),
 * for test preparation and for checks the UI deliberately does not offer.
 */
export async function api(
  page: Page,
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE',
  path: string,
  data?: unknown,
): Promise<APIResponse> {
  const cookies = await page.context().cookies(BASE_URL);
  const xsrf = cookies.find((c) => c.name === 'XSRF-TOKEN')?.value ?? '';
  return page.request.fetch(`${BASE_URL}/api/v1${path}`, {
    method,
    data: data === undefined ? undefined : JSON.stringify(data),
    headers: { 'Content-Type': 'application/json', 'X-XSRF-TOKEN': xsrf },
  });
}

/** JSON body of a successful API call (fails the test with the problem otherwise). */
export async function apiJson<T>(page: Page, method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, data?: unknown): Promise<T> {
  const res = await api(page, method, path, data);
  expect(res.ok(), `${method} ${path}: ${res.status()} ${await res.text()}`).toBe(true);
  return (await res.json()) as T;
}

/** Re-authenticates the page's session (sensitive admin actions need one within 10 minutes). */
export async function reauth(page: Page, acc: Account = account()): Promise<void> {
  const res = await api(page, 'POST', '/auth/reauth', { password: acc.password, code: await freshTotp(acc) });
  expect(res.status(), await res.text()).toBe(204);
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
