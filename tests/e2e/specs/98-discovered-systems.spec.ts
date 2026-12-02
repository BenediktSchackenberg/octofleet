import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Discovered systems in the style guide's list form: states as line tabs with their counts (the
// tab is the filter, kept in the URL), the shared table, texts from i18n, and the row actions work.
test('discovered systems: state tabs with counts, shared table, Provision moves a system on', async ({ page, request }) => {
  const hex = () => Math.floor(Math.random() * 256).toString(16).padStart(2, '0').toUpperCase();
  const base = `02:E2:${hex()}:${hex()}:${hex()}`;
  const suffix = base.replace(/:/g, '').toLowerCase();
  const macs = [`${base}:01`, `${base}:02`];
  for (const [i, m] of macs.entries()) {
    const r = await request.post(`${API_URL}/api/v1/discovered-systems/register`, {
      data: { mac_address: m, hostname: `e2e-pxe-${suffix}-${i}`, boot_mode: 'UEFI', manufacturer: 'Contoso', model: 'Test Box' },
    });
    expect(r.ok()).toBeTruthy();
  }
  const headers = await getAuthHeaders();
  const before = await (await request.get(`${API_URL}/api/v1/discovered-systems?limit=1`, { headers })).json();
  expect(before.counts.discovered).toBeGreaterThanOrEqual(2);

  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/discovered-systems', { waitUntil: 'domcontentloaded' });

  await expect(page.getByRole('heading', { name: 'Discovered systems', level: 1 })).toBeVisible();
  const tabs = page.getByRole('tablist', { name: 'State' });
  await expect(tabs.getByRole('tab', { name: /^Discovered \d+/ })).toContainText(String(before.counts.discovered));
  // no tiles, no emoji, no old top navigation inside the page
  await expect(page.locator('main')).not.toContainText('🔍');

  const row = page.getByRole('row', { name: new RegExp(`e2e-pxe-${suffix}-0`) });
  await expect(row).toContainText(macs[0]);
  await expect(row).toContainText('Contoso Test Box');
  await row.getByRole('button', { name: 'Provision' }).click();
  await expect(row).toContainText('Waiting for provisioning');

  // the state tab filters and lives in the URL
  await tabs.getByRole('tab', { name: /^Waiting for provisioning/ }).click();
  await expect(page).toHaveURL(/status=pending/);
  await expect(page.getByRole('row', { name: new RegExp(`e2e-pxe-${suffix}-0`) })).toBeVisible();
  await expect(page.getByRole('row', { name: new RegExp(`e2e-pxe-${suffix}-1`) })).toHaveCount(0);

  // paging stays within the API's bounds
  expect((await request.get(`${API_URL}/api/v1/discovered-systems?limit=501`, { headers })).status()).toBe(422);
  expect((await request.get(`${API_URL}/api/v1/discovered-systems?offset=-1`, { headers })).status()).toBe(422);

  for (const m of macs) await request.delete(`${API_URL}/api/v1/discovered-systems/${m}`, { headers });
});
