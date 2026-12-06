import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync } from 'node:fs';
import { createServer, Server } from 'node:https';
import { AddressInfo } from 'node:net';
import { join } from 'node:path';
import { Page } from '@playwright/test';
import { api, apiJson, expect, reauth, test, workDir } from './support';

/*
 * Connector flow against the real backend (1.2): create a `conn_tls` connector through the UI, dry run it (nothing
 * written, planned changes listed), then run it for real (a certificate asset appears with connector provenance).
 * The TLS endpoint is a local HTTPS server with a self-signed certificate on a free port of 127.0.0.1 (loopback
 * stays allowed by the outbound policy). Skipped, with the reason, when the backend has no connector API or no
 * `conn_tls` kind yet.
 */

const suffix = Date.now().toString(36);
const CN = `assetra-e2e-${suffix}`;
const NAME = `E2E TLS ${suffix}`;

interface Kind {
  key: string;
  module: string;
  available: boolean;
}

interface RunSummary {
  id: string;
  status: string;
  dry_run: boolean;
  counts: { created: number };
}

let server: Server | null = null;
let port = 0;
let serverError: string | null = null;
let connectorId = '';

/** Self-signed certificate with `openssl` (LibreSSL and OpenSSL both accept these options). */
function selfSignedCert(): { key: string; cert: string } {
  const dir = mkdtempSync(join(workDir(), 'tls-'));
  const key = join(dir, 'key.pem');
  const cert = join(dir, 'cert.pem');
  execFileSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', key, '-out', cert, '-days', '2', '-subj', `/CN=${CN}`], {
    stdio: 'pipe',
  });
  return { key: readFileSync(key, 'utf8'), cert: readFileSync(cert, 'utf8') };
}

/** The `conn_tls` kind, or the reason why the backend cannot run this suite yet. */
async function tlsKind(page: Page): Promise<Kind | string> {
  const res = await api(page, 'GET', '/connector-kinds?include_unavailable=true');
  if (!res.ok()) return `GET /connector-kinds answered ${res.status()}: the backend has no connector API yet`;
  const { items } = (await res.json()) as { items: Kind[] };
  const kind = items.find((k) => k.module === 'conn_tls');
  if (!kind) return `no conn_tls connector kind (kinds: ${items.map((k) => k.key).join(', ') || 'none'})`;
  if (!kind.available) return 'the conn_tls module is disabled';
  return kind;
}

async function requireKind(page: Page): Promise<Kind> {
  test.skip(!!serverError, serverError ?? '');
  await page.goto('/');
  const kind = await tlsKind(page);
  test.skip(typeof kind === 'string', typeof kind === 'string' ? kind : '');
  return kind as Kind;
}

/** Waits until a run has finished (the runner works in the app process; polls the API). */
async function finishedRun(page: Page, runId: string): Promise<RunSummary> {
  let last: RunSummary | null = null;
  await expect
    .poll(
      async () => {
        last = await apiJson<RunSummary>(page, 'GET', `/connector-runs/${runId}`);
        return last.status;
      },
      { timeout: 45_000, intervals: [500, 1000, 2000] },
    )
    .not.toMatch(/^(queued|running)$/);
  return last!;
}

/** The newest run of the connector after `before` (ids of earlier runs). */
async function newRun(page: Page, before: string[]): Promise<RunSummary> {
  let found: RunSummary | undefined;
  await expect
    .poll(
      async () => {
        const runs = await apiJson<{ items: RunSummary[] }>(page, 'GET', `/connectors/${connectorId}/runs`);
        found = runs.items.find((r) => !before.includes(r.id));
        return !!found;
      },
      { timeout: 15_000 },
    )
    .toBe(true);
  return found!;
}

async function runIds(page: Page): Promise<string[]> {
  const runs = await apiJson<{ items: RunSummary[] }>(page, 'GET', `/connectors/${connectorId}/runs`);
  return runs.items.map((r) => r.id);
}

async function certificateAssets(page: Page): Promise<{ id: string; name: string }[]> {
  const res = await apiJson<{ items: { id: string; name: string }[] }>(page, 'GET', `/assets?q=${encodeURIComponent(CN)}`);
  return res.items;
}

test.describe.serial('connectors (conn_tls)', () => {
  test.beforeAll(async () => {
    try {
      const { key, cert } = selfSignedCert();
      server = createServer({ key, cert }, (_req, res) => {
        res.writeHead(200, { 'Content-Type': 'text/plain' });
        res.end('assetra e2e');
      });
      await new Promise<void>((resolve, reject) => {
        server!.once('error', reject);
        server!.listen(0, '127.0.0.1', () => resolve());
      });
      port = (server.address() as AddressInfo).port;
    } catch (err) {
      serverError = `could not start the local HTTPS server: ${(err as Error).message}`;
    }
  });

  test.afterAll(async () => {
    await new Promise<void>((resolve) => (server ? server.close(() => resolve()) : resolve()));
  });

  test('creates a conn_tls connector through the UI', async ({ page }) => {
    const kind = await requireKind(page);
    // Creating a connector is a sensitive change: re-authenticate up front (the app would ask in a dialog).
    await reauth(page);

    await page.goto('/connectors/new');
    await page.getByTestId(`kind-${kind.key}`).click();
    await expect(page.getByTestId('connector-form')).toBeVisible();
    await page.locator('#cn-name').fill(NAME);
    connectorId = await page.locator('#cn-id').inputValue();
    expect(connectorId).toMatch(/^e2e-tls-/);

    if ((await page.locator('#cfg-endpoints-0-host').count()) === 0) await page.getByTestId('add-endpoints').click();
    await page.locator('#cfg-endpoints-0-host').fill('127.0.0.1');
    await page.locator('#cfg-endpoints-0-port').fill(String(port));
    await page.getByTestId('connector-save').click();

    await expect(page).toHaveURL(new RegExp(`/connectors/${connectorId}$`));
    await expect(page.getByTestId('connector-title')).toHaveText(NAME);
    await expect(page.getByTestId('outbound')).toContainText(`127.0.0.1:${port}`);
  });

  test('dry run lists the planned certificate and writes nothing', async ({ page }) => {
    await requireKind(page);
    test.skip(!connectorId, 'the connector was not created');
    const before = await runIds(page);

    await page.goto(`/connectors/${connectorId}`);
    await page.getByTestId('connector-dry-run').click();
    await expect(page).toHaveURL(new RegExp(`/connectors/${connectorId}/runs/[^/]+$`));
    const runId = page.url().split('/').at(-1)!;
    expect(before).not.toContain(runId);

    const run = await finishedRun(page, runId);
    expect(run.dry_run).toBe(true);
    expect(run.status).toBe('succeeded');
    await expect(page.getByTestId('dry-run-banner')).toBeVisible();
    await expect(page.getByTestId('run-status')).toContainText('Succeeded');
    await expect(page.locator('[data-testid="run-items"] tr[data-action="create"]')).toContainText(CN);
    await expect(page.getByTestId('run-log')).toBeVisible();
    expect(await certificateAssets(page)).toEqual([]);
  });

  test('real run creates the certificate asset with connector provenance', async ({ page }) => {
    await requireKind(page);
    test.skip(!connectorId, 'the connector was not created');
    const before = await runIds(page);

    await page.goto(`/connectors/${connectorId}`);
    await page.getByTestId('connector-run').click();
    const queued = await newRun(page, before);
    const run = await finishedRun(page, queued.id);
    expect(run.dry_run).toBe(false);
    expect(run.status).toBe('succeeded');
    expect(run.counts.created).toBe(1);

    await page.goto(`/connectors/${connectorId}/runs/${run.id}`);
    await expect(page.getByTestId('run-status')).toContainText('Succeeded');
    await expect(page.getByTestId('dry-run-banner')).toHaveCount(0);
    await expect(page.locator('[data-count="created"]')).toContainText('1');

    const assets = await certificateAssets(page);
    expect(assets).toHaveLength(1);
    await page.goto(`/assets/${assets[0].id}`);
    await expect(page.getByTestId('provenance').first()).toContainText(NAME);
    await page.goto(`/assets/${assets[0].id}?tab=sources`);
    await expect(page.getByTestId('sources-table')).toContainText(NAME);

    // The connector overview shows the run and the linked object.
    await page.goto(`/connectors/${connectorId}?tab=objects`);
    await expect(page.getByTestId('link-table')).toContainText(CN);
  });

  test('cleans up: deletes the connector through the UI', async ({ page }) => {
    await requireKind(page);
    test.skip(!connectorId, 'the connector was not created');
    await reauth(page);
    await page.goto(`/connectors/${connectorId}?tab=settings`);
    await page.getByTestId('connector-delete').click();
    await page.getByRole('alertdialog').getByRole('button', { name: 'Delete' }).click();
    await expect(page).toHaveURL(/\/connectors$/);
    const res = await api(page, 'GET', `/connectors/${connectorId}`);
    expect(res.status()).toBe(404);
  });
});
