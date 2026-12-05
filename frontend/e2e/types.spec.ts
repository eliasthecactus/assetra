import { Page } from '@playwright/test';
import { chooseOption, expect, test } from './support';

const suffix = Date.now().toString(36);
const TYPE_KEY = `e2e_widget_${suffix}`;
const TYPE_NAME = `E2E Widget ${suffix}`;

/** Opens the field dialog, lets `configure` fill it in and applies it. */
async function addField(page: Page, name: string, typeLabel: string | null, configure?: () => Promise<void>): Promise<void> {
  await page.getByTestId('add-field').click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  await dialog.locator('#fe-name').fill(name);
  if (typeLabel) await chooseOption(page, dialog.locator('#fe-type'), typeLabel);
  if (configure) await configure();
  await dialog.getByTestId('field-apply').click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByTestId('type-fields')).toContainText(name);
}

test('type designer: custom type with several field types, then an asset through the dynamic form', async ({ page }) => {
  await page.goto('/types');
  await page.getByTestId('new-type').click();
  await page.getByTestId('type-key').fill(TYPE_KEY);
  await page.getByTestId('type-name').fill(TYPE_NAME);

  // Status keys: at most 40 characters, like the server.
  await page.locator('#te-status').fill(`s${'x'.repeat(40)}`);
  await expect(page.getByTestId('status-error')).toHaveText('A state key can have at most 40 characters.');
  await page.locator('#te-status').fill('in_service');
  await expect(page.getByTestId('status-error')).toHaveCount(0);
  await page.locator('#te-status').press('Enter');
  await page.locator('#te-status').fill('scrapped');
  await page.locator('#te-status').press('Enter');

  await addField(page, 'serial', null, async () => {
    await page.locator('#fe-label').fill('Serial');
    await page.locator('label[for="fe-required"]').click();
  });
  await addField(page, 'ports', 'Whole number (int)', async () => {
    await expect(page.locator('#fe-min')).toBeVisible();
    await page.locator('#fe-min').fill('1');
    await page.locator('#fe-max').fill('48');
  });
  await addField(page, 'price', 'Amount with currency (money)', async () => {
    // The server rejects min/max on money fields: the designer does not offer them.
    await expect(page.locator('#fe-min')).toHaveCount(0);
    await expect(page.locator('#fe-max')).toHaveCount(0);
  });
  await addField(page, 'tier', 'Choice (enum)', async () => {
    await page.locator('#fe-values').fill('gold\nsilver');
  });
  await addField(page, 'warranty_end', 'Date (date)', async () => {
    await expect(page.getByTestId('fe-notify-hint')).toContainText('later module');
  });

  await page.getByTestId('type-save').click();
  await expect(page.getByTestId('type-details')).toContainText(TYPE_NAME);

  // The new type drives the asset form; client validation follows the field definitions.
  await page.goto(`/assets/new?type=${TYPE_KEY}`);
  await expect(page.getByTestId('asset-form')).toBeVisible();
  await page.locator('#asset-name').fill(`Widget ${suffix}`);
  await page.locator('#attr-ports').fill('99');
  await page.getByTestId('asset-save').click();
  await expect(page.locator('#attr-serial-error')).toBeVisible();
  await expect(page.locator('#attr-ports-error')).toBeVisible();

  await page.locator('#attr-serial').fill(`W-${suffix}`);
  await page.locator('#attr-ports').fill('24');
  await page.locator('#attr-price').fill('199.5');
  await page.locator('#attr-price-currency').fill('CHF');
  await chooseOption(page, page.locator('#attr-tier'), 'silver');
  await page.locator('#attr-warranty_end').fill('2028-06-30');
  await page.getByTestId('asset-save').click();

  await expect(page).toHaveURL(/\/assets\/[0-9a-f-]{36}$/);
  await expect(page.getByTestId('asset-title')).toHaveText(`Widget ${suffix}`);
  await expect(page.locator('dd[data-field="serial"]')).toContainText(`W-${suffix}`);
  await expect(page.locator('dd[data-field="ports"]')).toContainText('24');
  await expect(page.locator('dd[data-field="tier"]')).toContainText('silver');
  await expect(page.locator('dd[data-field="price"]')).toContainText('CHF');
});
