import { test, expect } from '@playwright/test';

async function english(page: import('@playwright/test').Page, path: string) {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto(path, { waitUntil: 'domcontentloaded' });
}

// Settings > Security: a section with the policy form, texts via i18n, saving works.
test('security settings: policy form saves', async ({ page }) => {
  await english(page, '/settings/security');
  await expect(page.getByRole('heading', { name: 'Security settings', level: 1 })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Password policy' })).toBeVisible();
  await page.getByRole('button', { name: 'Save policy' }).click();
  await expect(page.getByText('Password policy saved')).toBeVisible();
  await page.evaluate(() => localStorage.setItem('locale', 'de'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Sicherheitseinstellungen', level: 1 })).toBeVisible();
});

// Settings > Vulnerability matching: the shared table instead of boxes, the shared pager.
test('vulnerability matching: shared table, show checked software', async ({ page }) => {
  await english(page, '/settings/vulnerability-mappings');
  await expect(page.getByRole('heading', { name: 'Vulnerability matching', level: 1 })).toBeVisible();
  await page.getByLabel('Show checked software too').check();
  await expect(page.getByText(/software versions in the inventory/)).toBeVisible();
  await expect(page.locator('main .rounded-lg.border')).toHaveCount(0);
});
