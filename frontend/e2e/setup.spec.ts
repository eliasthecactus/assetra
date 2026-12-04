import { account, adminStorage, BASE_URL, expect, freshTotp, saveAccount, setupToken, test } from './support';

test('first start: setup wizard creates the admin, enrols TOTP and configures the instance', async ({ page }) => {
  const acc = account();

  // A fresh instance sends every visitor to the setup wizard.
  await page.goto('/');
  await expect(page).toHaveURL(/\/setup$/);
  await expect(page.getByTestId('setup-token-step')).toBeVisible();

  // 1. One-time setup token from the server (CLI, as documented for operators).
  await page.locator('#setup-token').fill(setupToken());
  await page.getByTestId('setup-next').click();

  // 2. Local admin; the wizard enforces the password policy on the client too.
  await expect(page.getByTestId('setup-admin-step')).toBeVisible();
  await page.locator('#setup-username').fill(acc.username);
  await page.locator('#setup-display-name').fill(acc.displayName);
  await page.locator('#setup-password').fill('too-short');
  await page.locator('#setup-password-repeat').fill('too-short');
  await page.getByTestId('setup-next').click();
  await expect(page.locator('#setup-password-error')).toBeVisible();
  await page.locator('#setup-password').fill(acc.password);
  await page.locator('#setup-password-repeat').fill(acc.password);
  await page.getByTestId('setup-next').click();

  // 3. TOTP enrolment: QR code plus the secret for manual entry.
  await expect(page.getByTestId('setup-totp-step')).toBeVisible();
  await expect(page.locator('app-qr-code canvas')).toBeVisible();
  const secret = await page.getByTestId('setup-totp-secret').getAttribute('data-secret');
  expect(secret).toMatch(/^[A-Z2-7]+=*$/);
  acc.totpSecret = secret;
  saveAccount(acc);
  await page.locator('#setup-code').fill('000000');
  await page.getByTestId('setup-next').click();
  await expect(page.locator('#setup-code-error')).toBeVisible();
  await page.locator('#setup-code').fill(await freshTotp());
  await page.getByTestId('setup-next').click();

  // 4. Base URL and modules.
  await expect(page.getByTestId('setup-configure-step')).toBeVisible();
  await expect(page.locator('#setup-base-url')).toHaveValue(BASE_URL);
  const itModule = page.locator('#setup-module-assets_it');
  if (!(await itModule.isChecked())) await itModule.check();
  await page.getByTestId('setup-next').click();

  // 5. First OIDC source is optional: skip it.
  await expect(page.getByTestId('setup-oidc-step')).toBeVisible();
  await page.getByTestId('setup-complete').click();

  // 6. Done: the admin is signed in and lands in the app.
  await expect(page.getByTestId('setup-done')).toBeVisible();
  await page.getByTestId('setup-finish').click();
  await expect(page).toHaveURL(/\/assets/);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await page.context().storageState({ path: adminStorage() });

  // The wizard is locked from now on.
  await page.goto('/setup');
  await expect(page.getByTestId('setup-token-step')).toHaveCount(0);
});
