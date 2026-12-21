import { test, expect } from '@playwright/test';
import { answerConfirm } from './helpers';

// Maintenance windows: English texts (the page was German only), the shared table and dialog,
// create, deactivate and delete a window. Times without seconds, in the user's 12/24-hour setting.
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
  await expect(row).toContainText('10:00 PM - 6:00 AM'); // the default 22:00-06:00, English is 12-hour
  await expect(row).not.toContainText(':00:00');
  await page.evaluate(() => localStorage.setItem('timeFormat', '24h'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('row', { name: new RegExp(name) })).toContainText('22:00 - 06:00');
  await row.getByRole('button', { name: 'Deactivate' }).click();
  await expect(row).toContainText('Inactive');
  await row.getByRole('button', { name: `Delete ${name}` }).click();
  await answerConfirm(page, 'window-delete-confirm', true, `Delete the maintenance window "${name}"?`);
  await expect(page.getByRole('row', { name: new RegExp(name) })).toHaveCount(0);
});
