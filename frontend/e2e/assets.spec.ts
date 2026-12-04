import { Page } from '@playwright/test';
import { chooseOption, expect, test } from './support';

const suffix = Date.now().toString(36);
const NAME = `E2E Laptop ${suffix}`;
const SERIAL = `SN-E2E-${suffix}`;

async function createLaptop(page: Page, name: string, serial: string, hostname: string): Promise<void> {
  await page.goto('/assets/new');
  await expect(page.getByTestId('asset-type-picker')).toBeVisible();
  await chooseOption(page, page.getByTestId('asset-type-select'), /^\s*Laptop$/);
  await page.getByTestId('asset-type-next').click();
  await expect(page.getByTestId('asset-form')).toBeVisible();
  await page.locator('#asset-name').fill(name);
  await page.locator('#attr-serial_number').fill(serial);
  await page.locator('#attr-hostname').fill(hostname);
  await page.getByTestId('asset-save').click();
}

test.describe.serial('asset CRUD', () => {
  test('creates an asset through the type picker and the dynamic form', async ({ page }) => {
    // Client validation first: name and a hostname that breaks the type's regex.
    await page.goto('/assets/new?type=laptop');
    await page.locator('#attr-hostname').fill('-bad host-');
    await page.getByTestId('asset-save').click();
    await expect(page.locator('#asset-name-error')).toBeVisible();
    await expect(page.locator('#attr-hostname-error')).toBeVisible();

    await createLaptop(page, NAME, SERIAL, `e2e-${suffix}`);
    await expect(page).toHaveURL(/\/assets\/[0-9a-f-]{36}$/);
    await expect(page.getByTestId('asset-title')).toHaveText(NAME);
    await expect(page.locator('dd[data-field="serial_number"]')).toContainText(SERIAL);
  });

  test('maps a unique clash from the server to the field', async ({ page }) => {
    await createLaptop(page, `${NAME} duplicate`, SERIAL, `e2e-dup-${suffix}`);
    await expect(page.locator('#attr-serial_number-error')).toBeVisible();
    await expect(page).toHaveURL(/\/assets\/new/);
  });

  test('lists, filters and opens the asset', async ({ page }) => {
    await page.goto('/assets?type=laptop');
    await expect(page.getByTestId('asset-table')).toBeVisible();
    await page.getByTestId('asset-search').fill(suffix);
    await expect(page).toHaveURL(new RegExp(`q=${suffix}`));
    const link = page.getByTestId('asset-link').filter({ hasText: NAME });
    await expect(link).toHaveCount(1);

    // The URL is the state: a reload keeps filter and results.
    await page.reload();
    await expect(page.getByTestId('asset-link').filter({ hasText: NAME })).toHaveCount(1);
    await page.getByTestId('asset-link').filter({ hasText: NAME }).click();
    await expect(page.getByTestId('asset-title')).toHaveText(NAME);
  });

  test('edits the asset and records the change in the history', async ({ page }) => {
    await page.goto(`/assets?type=laptop&q=${suffix}`);
    await page.getByTestId('asset-link').filter({ hasText: NAME }).click();
    await page.getByTestId('asset-edit').click();
    await expect(page.getByTestId('asset-form')).toBeVisible();
    await expect(page.locator('#attr-serial_number')).toHaveValue(SERIAL);
    await page.locator('#attr-hostname').fill(`e2e-edited-${suffix}`);
    await page.getByTestId('asset-save').click();

    await expect(page.locator('dd[data-field="hostname"]')).toContainText(`e2e-edited-${suffix}`);
    await page.getByTestId('tab-history').click();
    await expect(page.getByText(`e2e-edited-${suffix}`).last()).toBeVisible();
  });

  test('deletes and restores the asset', async ({ page }) => {
    await page.goto(`/assets?type=laptop&q=${suffix}`);
    await page.getByTestId('asset-link').filter({ hasText: NAME }).click();
    await expect(page.getByTestId('asset-title')).toHaveText(NAME);
    const url = page.url();
    await page.getByTestId('asset-delete').click();
    await page.locator('#delete-reason').fill('e2e test');
    await page.getByTestId('asset-delete-confirm').click();

    // The detail page stays and shows the deletion; the asset leaves the default list.
    await expect(page.getByTestId('asset-restore')).toBeVisible();
    await expect(page.locator('p-message').filter({ hasText: /was deleted on/ })).toBeVisible();
    await page.goto(`/assets?type=laptop&q=${suffix}`);
    await expect(page.getByTestId('asset-table')).toBeVisible();
    await expect(page.getByTestId('asset-link').filter({ hasText: NAME })).toHaveCount(0);

    // Restore from the detail page.
    await page.goto(url);
    await page.getByTestId('asset-restore').click();
    await expect(page.getByTestId('asset-delete')).toBeVisible();
    await page.goto(`/assets?type=laptop&q=${suffix}`);
    await expect(page.getByTestId('asset-link').filter({ hasText: NAME })).toHaveCount(1);
  });
});
