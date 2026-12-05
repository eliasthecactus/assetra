import { Page } from '@playwright/test';
import { apiJson, chooseOption, expect, reauth, secondAccount, test } from './support';

const suffix = Date.now().toString(36);
const ROLE_KEY = `e2e_auditor_${suffix}`;
const ROLE_NAME = `E2E Auditor ${suffix}`;
const TAG = `e2e-tag-${suffix}`;

/** Ticks a PrimeNG checkbox through its label (ids may contain `:` and `.`). */
async function tick(page: Page, inputId: string): Promise<void> {
  await page.locator(`label[for="${inputId}"]`).click();
}

test.describe.serial('administration', () => {
  test('creates a custom role; the client enforces the server key rule', async ({ page }) => {
    await page.goto('/admin/roles');
    await page.getByRole('button', { name: 'New role' }).click();

    // A hyphen is not allowed in role keys (server rule ^[a-z][a-z0-9_]{1,62}$).
    await page.locator('#role-key').fill('e2e-auditor');
    await page.locator('#role-name').fill(ROLE_NAME);
    await tick(page, 'perm-assets:read');
    await tick(page, 'perm-audit:read');
    await page.getByRole('button', { name: 'Save' }).click();
    await expect(page.locator('#role-key-help')).toHaveText(/lowercase letters, digits or "_"/);

    await page.locator('#role-key').fill(ROLE_KEY);
    await page.getByRole('button', { name: 'Save' }).click();
    const row = page.locator('tr').filter({ hasText: ROLE_KEY });
    await expect(row).toBeVisible();
    await expect(row).toContainText(ROLE_NAME);
    await expect(row.locator('td').nth(3)).toHaveText('2');
  });

  test('grants all permissions of a module (isms.*) to the custom role', async ({ page }) => {
    await page.goto('/admin/roles');
    await page.getByRole('button', { name: `Edit ${ROLE_NAME}` }).click();
    await tick(page, 'perm-isms:read');
    await tick(page, 'perm-isms.*');

    // The module's permissions are covered by the wildcard: shown checked and locked.
    for (const key of ['isms:read', 'isms:write', 'isms:approve']) {
      const input = page.locator(`input[id="perm-${key}"]`);
      await expect(input).toBeChecked();
      await expect(input).toBeDisabled();
    }
    await expect(page.locator('.perm-section[data-module="isms"]')).toContainText('covered by isms.*');
    await page.getByRole('button', { name: 'Save' }).click();
    await expect(page.locator('tr').filter({ hasText: ROLE_KEY }).locator('td').nth(3)).toHaveText('3');

    // Saved as the wildcard alone: the covered isms:read is dropped as redundant.
    const roles = await apiJson<{ items: { key: string; permissions: string[] }[] }>(page, 'GET', '/admin/roles');
    const saved = roles.items.find((r) => r.key === ROLE_KEY);
    expect(saved?.permissions).toEqual(['assets:read', 'audit:read', 'isms.*']);

    // Reopened, the wildcard shows in its module group, not under "Other permissions".
    await page.getByRole('button', { name: `Edit ${ROLE_NAME}` }).click();
    await expect(page.locator('input[id="perm-isms.*"]')).toBeChecked();
    await expect(page.getByText('Other permissions on this role:')).toHaveCount(0);
    await page.getByRole('button', { name: 'Cancel' }).click();
  });

  test('assigns the role to a user, restricted to a scope', async ({ page }) => {
    const other = secondAccount();
    await page.goto('/admin/users');
    // Role assignments are sensitive: they need a re-authentication within the last 10 minutes.
    await reauth(page);
    await page.getByRole('button', { name: `Manage ${other.displayName}` }).click();
    const detail = page.getByTestId('user-detail');
    await expect(detail).toContainText(other.username);

    await chooseOption(page, page.locator('#assign-role'), ROLE_NAME);
    await tick(page, 'assign-restrict');
    await detail.locator('p-multiselect').filter({ has: page.locator('#assign-scope-types') }).click();
    await page.getByRole('option', { name: 'Laptop (laptop)' }).click();
    await page.keyboard.press('Escape');
    await detail.getByRole('button', { name: 'Add' }).click();

    const assignment = detail.locator('tr').filter({ hasText: ROLE_KEY });
    await expect(assignment).toBeVisible();
    await expect(assignment).toContainText('Laptop');
    await expect(assignment).not.toContainText('Unrestricted');
  });

  test('creates a tag restricted to an asset type', async ({ page }) => {
    await page.goto('/admin/organisation');
    await expect(page.locator('#tag-scope-help')).toHaveText(/Restricts the tag to assets of this type and its subtypes/);
    await page.locator('#tag-name').fill(TAG);
    await chooseOption(page, page.getByTestId('tag-scope'), 'Laptop (laptop)');
    await page.locator('form').filter({ has: page.locator('#tag-name') }).getByRole('button', { name: 'Add' }).click();

    const row = page.locator('tr').filter({ hasText: TAG });
    await expect(row).toBeVisible();
    await expect(row).toContainText('Laptop (laptop)');
  });

  test('disables and enables a module; the navigation follows', async ({ page }) => {
    await page.goto('/admin/modules');
    const nav = page.getByRole('navigation').first();
    const ismsLink = nav.getByRole('link', { name: 'ISMS', exact: true });
    await expect(ismsLink).toBeVisible();

    const isms = page.locator('li[data-module="isms"]');
    await isms.getByRole('button', { name: /^Disable/ }).click();
    await page.getByRole('alertdialog').getByRole('button', { name: 'Disable' }).click();
    await expect(isms).toContainText('Disabled');
    await expect(ismsLink).toHaveCount(0);
    await expect(nav.getByRole('link', { name: 'ISMS approvals' })).toHaveCount(0);

    // A disabled module's pages are gone.
    await page.goto('/isms');
    await expect(page).toHaveURL(/\/not-found$/);

    await page.goto('/admin/modules');
    await isms.getByRole('button', { name: /^Enable/ }).click();
    await expect(isms).toContainText('Enabled');
    await expect(ismsLink).toBeVisible();
    await expect(nav.getByRole('link', { name: 'ISMS approvals' })).toBeVisible();
  });

  test('audit log lists the changes and its hash chain verifies', async ({ page }) => {
    await page.goto('/admin/audit');
    await page.locator('#au-entity').fill('role');
    await page.locator('form[role="search"]').getByRole('button', { name: 'Apply' }).click();
    await expect(page.getByText(ROLE_KEY).first()).toBeVisible();

    await page.getByRole('button', { name: 'Verify hash chain' }).click();
    await expect(page.getByTestId('audit-verify-result')).toContainText('The hash chain is intact');
  });
});
