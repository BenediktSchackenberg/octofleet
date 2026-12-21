import { test, expect } from '@playwright/test';
import { getAuthHeaders, API_URL } from './helpers';

// Note: Auth state from global-setup may not work reliably
// Tests handle login inline if needed

test.describe('Authentication', () => {
  test.beforeEach(async ({ page }) => {
    // Clear any existing auth to test fresh login
    await page.context().clearCookies();
    await page.context().clearPermissions();
    // Also clear localStorage (where JWT token is stored)
    await page.goto('/login', { waitUntil: 'domcontentloaded' });
    await page.evaluate(() => localStorage.clear());
  });

  test('should show login page when not authenticated', async ({ page }) => {
    await page.goto('/', { waitUntil: 'domcontentloaded' });
    // Should redirect to login
    await expect(page).toHaveURL(/.*login.*/, { timeout: 10000 });
  });

  // The admin of the test stack (global-setup.ts). The form is rendered by React after domcontentloaded:
  // wait for it (locator.isVisible() does not wait - these tests used to skip themselves every time)
  const PASSWORD = process.env.TEST_PASSWORD || 'admin';

  async function loginForm(page: import('@playwright/test').Page) {
    await page.goto('/login', { waitUntil: 'domcontentloaded' });
    const username = page.locator('input#username');
    await expect(username).toBeVisible({ timeout: 15_000 });
    return { username, password: page.locator('input#password'), submit: page.locator('button[type="submit"]') };
  }

  test('should login with valid credentials', async ({ page }) => {
    const form = await loginForm(page);
    await form.username.fill('admin');
    await form.password.fill(PASSWORD);
    await form.submit.click();
    await expect(page).not.toHaveURL(/\/login/, { timeout: 15_000 });
    expect(await page.evaluate(() => localStorage.length)).toBeGreaterThan(0);
  });

  test('should reject invalid credentials', async ({ page }) => {
    const form = await loginForm(page);
    await form.username.fill('admin');
    await form.password.fill('wrongpassword');
    await form.submit.click();
    // an error is shown and the user stays on the login page
    await expect(page.locator('form div.text-red-500')).toBeVisible({ timeout: 10_000 });
    await expect(page).toHaveURL(/\/login/);
  });

  test('should logout successfully', async ({ page, request }) => {
    // its own user: a logout ends every session of the account (session_version), the shared admin's too
    const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
    const username = `e2e-logout-${Date.now()}`;
    const password = `Logout-${Date.now()}-x9!`;
    const created = await request.post(`${API_URL}/api/v1/users`, { headers, data: { username, password } });
    expect(created.ok()).toBeTruthy();
    const uid = (await created.json()).id as string;
    try {
      expect((await request.post(`${API_URL}/api/v1/users/${uid}/roles/viewer`, { headers })).ok()).toBeTruthy();
      const form = await loginForm(page);
      await form.username.fill(username);
      await form.password.fill(password);
      await form.submit.click();
      await expect(page).not.toHaveURL(/\/login/, { timeout: 15_000 });
      await page.getByRole('button', { name: /^(Logout|Abmelden|Cerrar sesión)$/ }).click();
      await expect(page).toHaveURL(/\/login/, { timeout: 10_000 });
    } finally {
      await request.delete(`${API_URL}/api/v1/users/${uid}`, { headers });
    }
  });
});
