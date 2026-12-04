import { test, expect } from '@playwright/test';

// Admin > Provisioning settings: English page (it was German only), sections, save works and says so.
test('provisioning settings: translated sections, change and save a field', async ({ page }) => {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/settings/provisioning', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Provisioning settings', level: 1 })).toBeVisible();
  for (const name of ['Server and network', 'Ubuntu and NFS', 'Windows network shares', 'Virtual machines', 'Folders and tools']) {
    await expect(page.getByRole('heading', { name })).toBeVisible();
  }
  expect(await page.locator('main').innerText()).not.toMatch(/Einstellungen werden geladen|Speichern|Netzwerk/);

  const field = page.getByLabel('PXE network interface');
  const before = await field.inputValue();
  await field.fill(before === 'eth9' ? 'eth8' : 'eth9');
  await expect(page.getByText('Unsaved changes')).toBeVisible();
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Saved.' })).toBeVisible();
  await field.fill(before);
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByText('Unsaved changes')).toHaveCount(0);
});
