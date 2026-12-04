import { account, adminStorage, expect, freshTotp, login, test } from './support';

test.describe('local login with TOTP', () => {
  test('redirects to the login, rejects a wrong code and returns to the requested page', async ({ page }) => {
    await page.goto('/assets?type=laptop');
    await expect(page).toHaveURL(/\/login\?next=/);
    await expect(page.getByTestId('login-form')).toBeVisible();

    const acc = account();
    await page.locator('#login-username').fill(acc.username);
    await page.locator('#login-password').fill(acc.password);
    const good = await freshTotp();
    await page.locator('#login-code').fill(good === '000000' ? '111111' : '000000');
    await page.getByTestId('login-submit').click();
    await expect(page.getByTestId('login-error')).toBeVisible();
    await expect(page).toHaveURL(/\/login/);

    await page.locator('#login-code').fill(good);
    await page.getByTestId('login-submit').click();
    await expect(page).toHaveURL(/\/assets\?type=laptop$/);
    await expect(page.getByTestId('asset-table')).toBeVisible();
    await page.context().storageState({ path: adminStorage() });
  });

  test('signs out and back in', async ({ page }) => {
    await page.goto('/login');
    await login(page);
    await expect(page).toHaveURL(/\/assets/);

    await page.getByTestId('user-menu').click();
    await page.getByRole('menuitem', { name: /sign out/i }).click();
    await expect(page).toHaveURL(/\/login/);

    await page.goto('/assets');
    await expect(page).toHaveURL(/\/login\?next=%2Fassets/);
  });

  test('shows errors returned by an identity provider', async ({ page }) => {
    await page.goto('/login?error=not_provisioned');
    await expect(page.getByTestId('login-idp-error')).toBeVisible();
  });
});
