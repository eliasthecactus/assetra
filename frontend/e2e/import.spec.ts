import { chooseOption, expect, test } from './support';

const suffix = Date.now().toString(36);

const CSV = [
  'Name,Serial number,hostname,Operating system',
  `Import A ${suffix},SN-IMP-A-${suffix},imp-a-${suffix},Linux`,
  `Import B ${suffix},SN-IMP-B-${suffix},imp-b-${suffix},macOS`,
].join('\n');

test('imports a CSV file: auto-matched mapping, dry run, apply', async ({ page }) => {
  await page.goto('/import');
  await page.getByTestId('import-file').setInputFiles({
    name: 'laptops.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(CSV, 'utf8'),
  });
  await expect(page.getByText('laptops.csv')).toBeVisible();
  await page.getByTestId('import-next').click();

  await chooseOption(page, page.getByTestId('import-type'), 'Laptop (laptop)');
  await page.getByTestId('import-next').click();

  // Columns are matched by key and by label.
  await expect(page.getByTestId('import-mapping-Name')).toContainText(/name/i);
  await expect(page.getByTestId('import-mapping-Serial number')).toContainText('Serial number');
  await expect(page.getByTestId('import-mapping-hostname')).toContainText('Hostname');
  await expect(page.getByTestId('import-mapping-Operating system')).toContainText('Operating system');
  await page.getByTestId('import-next').click();

  await page.getByTestId('import-dry-run').click();
  const preview = page.getByTestId('import-summary');
  await expect(preview).toContainText(/2\s*rows/);
  await expect(preview).toContainText(/2\s*to create/);
  // Rows are numbered like in the file (data rows from 1).
  const firstRow = page.locator('tbody tr').filter({ hasText: `Import A ${suffix}` });
  await expect(firstRow.locator('td').first()).toHaveText('1');

  await page.getByTestId('import-apply').click();
  await expect(page.getByText('The import was applied.')).toBeVisible();
  await expect(page.getByTestId('import-summary')).toContainText(/2\s*to create/);

  await page.goto(`/assets?type=laptop&q=${suffix}`);
  await expect(page.getByTestId('asset-link')).toHaveCount(2);
});
