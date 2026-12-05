import { Asset } from '../src/app/api/models';
import { apiJson, chooseOption, expect, test } from './support';

const suffix = Date.now().toString(36);
const NAMES = ['A', 'B', 'C'].map((n) => `Bulk ${n} ${suffix}`);

test('bulk edit: select several assets, change their status, verify', async ({ page }) => {
  await page.goto('/assets');
  const ids: string[] = [];
  for (const [i, name] of NAMES.entries()) {
    const asset = await apiJson<Asset>(page, 'POST', '/assets', {
      type_key: 'laptop',
      name,
      status: 'in_use',
      attributes: { serial_number: `SN-BULK-${i}-${suffix}`, hostname: `bulk-${i}-${suffix}` },
    });
    ids.push(asset.id);
  }
  // A fourth asset matching the search that stays unselected must not change.
  const untouched = await apiJson<Asset>(page, 'POST', '/assets', {
    type_key: 'laptop',
    name: `Bulk D ${suffix}`,
    status: 'in_use',
    attributes: { serial_number: `SN-BULK-D-${suffix}`, hostname: `bulk-d-${suffix}` },
  });

  await page.goto(`/assets?type=laptop&q=${suffix}&sort=name`);
  await expect(page.getByTestId('asset-link')).toHaveCount(4);
  for (const name of NAMES) {
    await page.getByRole('checkbox', { name: `Select ${name}` }).click();
  }
  await expect(page.getByRole('region', { name: 'Bulk actions' })).toContainText('3 selected');

  await page.getByTestId('bulk-edit').click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('Edit 3 assets');
  await chooseOption(page, dialog.locator('#b-status'), 'In repair');
  await dialog.locator('#b-reason').fill('e2e bulk edit');
  await dialog.getByTestId('bulk-apply').click();
  await expect(dialog).toHaveCount(0);

  for (const name of NAMES) {
    await expect(page.locator('tr').filter({ hasText: name })).toContainText('In repair');
  }
  await expect(page.locator('tr').filter({ hasText: `Bulk D ${suffix}` })).toContainText('In use');

  for (const id of ids) {
    const asset = await apiJson<Asset>(page, 'GET', `/assets/${id}`);
    expect(asset.status).toBe('in_repair');
    expect(asset.version).toBe(2);
  }
  expect((await apiJson<Asset>(page, 'GET', `/assets/${untouched.id}`)).status).toBe('in_use');

  // The change is recorded with its reason in the history of each asset.
  await page.goto(`/assets/${ids[0]}?tab=history`);
  await expect(page.getByText('e2e bulk edit').first()).toBeVisible();
});
