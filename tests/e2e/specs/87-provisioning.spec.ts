import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Provisioning: line tabs with counts, the shared tables, the new-job dialog in the shared dialog
// with checks in place (no alert()), texts via i18n; images show with the OS mark.
test('provisioning: tabs, images table, new-job dialog checks the MAC', async ({ page, request }) => {
  const name = `e2e-img-${Date.now().toString(36)}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/provisioning/images`, { headers, data: { name, display_name: `E2E ${name}`, wim_path: '/images/e2e.wim', os_type: 'windows-server' } })).ok()).toBeTruthy();

  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/provisioning', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Provisioning', level: 1 })).toBeVisible();
  await page.getByRole('tab', { name: /Images/ }).click();
  await expect(page).toHaveURL(/tab=images/);
  await expect(page.getByRole('row', { name: new RegExp(name) }).locator('svg[data-os="windows"]')).toHaveCount(1);

  page.on('dialog', () => { throw new Error('no alert() expected'); });
  await page.getByRole('button', { name: 'New job' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('MAC address', { exact: true }).fill('not-a-mac');
  await dialog.getByRole('button', { name: 'Create job' }).click();
  await expect(dialog.getByRole('alert')).toContainText('Enter a MAC address');
  await dialog.getByLabel('New virtual machine').check();
  await expect(dialog.getByRole('combobox', { name: 'Hypervisor' })).toBeVisible();
});
