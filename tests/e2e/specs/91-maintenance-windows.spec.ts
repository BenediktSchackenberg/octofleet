import { test, expect } from '@playwright/test';

// Maintenance windows: English texts (the page was German only), the shared table and dialog,
// create, deactivate and delete a window.
test('maintenance windows: create, deactivate, delete in the shared table', async ({ page }) => {
  const name = `e2e-window-${Date.now().toString(36)}`;
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/settings/maintenance-windows', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Maintenance windows', level: 1 })).toBeVisible();
  expect(await page.locator('main').innerText()).not.toMatch(/Wartungsfenster|🕐/);
  await page.getByRole('button', { name: 'New window' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Name').fill(name);
  await dialog.getByLabel('Sat').check();
  await dialog.getByRole('button', { name: 'Create', exact: true }).click();
  const row = page.getByRole('row', { name: new RegExp(name) });
  await expect(row).toContainText('Sat');
  await expect(row).toContainText('Active');
  await row.getByRole('button', { name: 'Deactivate' }).click();
  await expect(row).toContainText('Inactive');
  page.once('dialog', (d) => d.accept());
  await row.getByRole('button', { name: `Delete ${name}` }).click();
  await expect(page.getByRole('row', { name: new RegExp(name) })).toHaveCount(0);
});
