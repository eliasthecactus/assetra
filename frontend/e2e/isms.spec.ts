import { Page } from '@playwright/test';
import { Asset, IsmsChangeRequest, Protection } from '../src/app/api/models';
import { api, apiJson, BASE_URL, chooseOption, expect, login, secondAccount, test } from './support';

const suffix = Date.now().toString(36);
const PROCESS = `E2E Payroll ${suffix}`;
const HOST = `E2E Payroll host ${suffix}`;

let processId = '';
let hostId = '';

/** Effective level shown for one objective in the protection panel (rows: confidentiality, integrity, availability). */
function effective(page: Page, objective: 'Confidentiality' | 'Integrity' | 'Availability') {
  return page.getByTestId('protection-panel').locator('table.cia tr').filter({ hasText: objective }).locator('td').nth(2);
}

async function setLevels(page: Page, levels: { c?: string; i?: string; a?: string }, comment?: string): Promise<void> {
  await page.getByTestId('protection-edit').click();
  const form = page.getByTestId('protection-form');
  if (levels.c) await chooseOption(page, form.locator('#prot-confidentiality'), levels.c);
  if (levels.i) await chooseOption(page, form.locator('#prot-integrity'), levels.i);
  if (levels.a) await chooseOption(page, form.locator('#prot-availability'), levels.a);
  if (comment) await form.locator('#prot-comment').fill(comment);
  await form.getByTestId('protection-save').click();
}

test.describe.serial('ISMS', () => {
  test('rates a business process; a supporting asset inherits it through a relation', async ({ page }) => {
    await page.goto('/isms');
    processId = (
      await apiJson<Asset>(page, 'POST', '/assets', { type_key: 'business_process', name: PROCESS, status: 'active' })
    ).id;
    hostId = (
      await apiJson<Asset>(page, 'POST', '/assets', {
        type_key: 'laptop',
        name: HOST,
        attributes: { serial_number: `SN-ISMS-${suffix}`, hostname: `isms-${suffix}` },
      })
    ).id;

    // The overview lists exactly the unclassified primary assets.
    await page.reload();
    await page.getByTestId('show-unclassified').click();
    const unclassified = page.getByTestId('unclassified-list');
    await expect(unclassified.getByRole('link', { name: PROCESS })).toBeVisible();
    await expect(unclassified.getByRole('link', { name: HOST })).toHaveCount(0);

    // Rate the process: confidentiality "Very high" makes it a crown jewel.
    await page.goto(`/assets/${processId}?tab=protection`);
    await expect(page.getByTestId('protection-panel')).toContainText('Primary asset');
    await setLevels(page, { c: 'Very high', i: 'Medium', a: 'High' });
    await expect(page.getByTestId('protection-form')).toHaveCount(0);
    await expect(effective(page, 'Confidentiality')).toHaveText('Very high');
    await expect(effective(page, 'Availability')).toHaveText('High');

    // The process uses the host: protection flows along the relation (from → to).
    await page.goto(`/assets/${processId}?tab=relations`);
    const form = page.getByTestId('relation-form');
    await chooseOption(page, form.locator('#rel-type'), /^uses/);
    await form.locator('#rel-target').fill(HOST);
    await page.getByRole('option', { name: new RegExp(HOST) }).first().click();
    await form.getByTestId('relation-add').click();
    await expect(page.getByTestId('relations-panel').getByRole('link', { name: HOST })).toBeVisible();

    await page.goto(`/assets/${hostId}?tab=protection`);
    const panel = page.getByTestId('protection-panel');
    await expect(panel).toContainText('Supporting asset');
    await expect(effective(page, 'Confidentiality')).toHaveText('Very high');
    await expect(effective(page, 'Integrity')).toHaveText('Medium');
    await expect(panel.getByRole('link', { name: PROCESS })).toBeVisible();

    // Rated now: no longer in the unclassified list.
    await page.goto('/isms');
    await expect(page.getByRole('link', { name: PROCESS })).toBeVisible(); // crown jewels table
    await expect(page.getByTestId('unclassified-list').getByRole('link', { name: PROCESS })).toHaveCount(0);
  });

  test('four-eyes: lowering a crown jewel waits for a second person', async ({ page, browser }) => {
    // User A (the admin) lowers confidentiality: held back as a change request.
    await page.goto(`/assets/${processId}?tab=protection`);
    await expect(page.getByTestId('pending-request')).toHaveCount(0);
    await page.getByTestId('protection-edit').click();
    await expect(page.getByTestId('crown-jewel-hint')).toBeVisible();
    await page.getByRole('button', { name: 'Cancel' }).click();
    await setLevels(page, { c: 'Medium' }, `e2e lower ${suffix}`);
    await expect(page.getByText('Change submitted for approval')).toBeVisible();
    const banner = page.getByTestId('pending-request');
    await expect(banner).toContainText('Change awaiting approval');
    await expect(banner).toContainText('E2E Admin');
    await expect(banner.getByTestId('change-request-comment')).toHaveText(`e2e lower ${suffix}`);
    await expect(banner.getByTestId('request-withdraw')).toBeVisible();
    await expect(effective(page, 'Confidentiality')).toHaveText('Very high');

    // A cannot approve their own request: the UI disables it and the server refuses it.
    await page.goto('/isms/approvals');
    const own = page.locator('[data-role="change-request"]').filter({ hasText: PROCESS });
    await expect(own).toContainText('Pending');
    await expect(own.getByTestId('request-approve').locator('button')).toBeDisabled();
    await expect(own.getByTestId('request-reject').locator('button')).toBeDisabled();
    await expect(own.getByTestId('own-request-hint')).toBeVisible();
    const pending = await apiJson<{ items: IsmsChangeRequest[] }>(page, 'GET', `/isms/change-requests?status=pending&asset_id=${processId}`);
    expect(pending.items).toHaveLength(1);
    const requestId = pending.items[0].id;
    const selfApprove = await api(page, 'POST', `/isms/change-requests/${requestId}/approve`, { comment: 'self' });
    expect(selfApprove.status()).toBe(403);

    // User B, a second administrator, signs in and approves.
    const other = secondAccount();
    // A fresh context without the admin's stored session.
    const context = await browser.newContext({ baseURL: BASE_URL, locale: 'en-US', storageState: { cookies: [], origins: [] } });
    try {
      const second = await context.newPage();
      await second.goto('/login?next=%2Fisms%2Fapprovals');
      await login(second, other);
      await expect(second).toHaveURL(/\/isms\/approvals$/);
      const card = second.locator('[data-role="change-request"]').filter({ hasText: PROCESS });
      await expect(card).toContainText('E2E Admin');
      await card.getByTestId('request-approve').click();
      const dialog = second.getByRole('dialog');
      await dialog.locator('#decision-comment').fill('approved in e2e');
      await dialog.getByTestId('decision-submit').click();
      await expect(second.getByText('Change approved and applied')).toBeVisible();
      await expect(second.getByTestId('approvals-empty')).toBeVisible();

      await second.getByTestId('approvals-filter').getByText('Approved', { exact: true }).click();
      const decided = second.locator('[data-role="change-request"]').filter({ hasText: PROCESS });
      await expect(decided).toContainText(`Approved by ${other.displayName}`);
      await expect(decided).toContainText('approved in e2e');
    } finally {
      await context.close();
    }

    // Applied: the process and the inheriting host show the lowered value, the banner is gone.
    await page.goto(`/assets/${processId}?tab=protection`);
    await expect(effective(page, 'Confidentiality')).toHaveText('Medium');
    await expect(page.getByTestId('pending-request')).toHaveCount(0);
    const protection = await apiJson<Protection>(page, 'GET', `/isms/assets/${hostId}/protection`);
    expect(protection.effective.confidentiality).toBe(2);
    const request = await apiJson<IsmsChangeRequest>(page, 'GET', `/isms/change-requests/${requestId}`);
    expect(request.status).toBe('approved');
    expect(request.decided_by_name).toBe(other.displayName);
  });
});
