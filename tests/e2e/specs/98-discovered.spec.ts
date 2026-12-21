import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Fleet -> Discovered: one list of every device without an agent. PXE self-registrations (the provisioning
// registry) are rows with the source PXE and their provisioning state; the old /discovered-systems link lands on
// that filter, and Provision, Ignore and paging work against the real API.
test('discovered: PXE registrations are rows of the one list, Provision and Ignore work', async ({ page, request }) => {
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

  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/discovered-systems', { waitUntil: 'domcontentloaded' });
  await expect(page).toHaveURL(/\/discovered\?source=pxe$/);
  await expect(page.getByRole('heading', { name: 'Discovered', level: 1 })).toBeVisible();
  await page.getByLabel('Search name, IP or MAC').fill(`e2e-pxe-${suffix}`);

  const row = page.getByRole('row', { name: new RegExp(`e2e-pxe-${suffix}-0`) });
  await expect(row).toContainText(macs[0].toLowerCase());
  await expect(row).toContainText('Contoso Test Box');
  await expect(row).toContainText('PXE');
  await row.getByRole('button', { name: 'Provision' }).click();
  await expect(row).toContainText('Waiting for provisioning');
  const pending = await (await request.get(`${API_URL}/api/v1/discovered-systems/${macs[0]}`, { headers })).json();
  expect(pending.status).toBe('pending');

  const other = page.getByRole('row', { name: new RegExp(`e2e-pxe-${suffix}-1`) });
  // the actions besides the primary one are in the row's "..." menu
  await other.getByRole('button', { name: /^More actions for/ }).click();
  await page.getByRole('menuitem', { name: 'Ignore', exact: true }).click();
  await expect(other).toHaveCount(0);
  // the summary line's counts are the views: Ignored shows it, with the filters kept
  await page.getByTestId('discovered-view-ignored').click();
  await expect(page.getByRole('row', { name: new RegExp(`e2e-pxe-${suffix}-1`) })).toContainText('Ignored');
  await expect(page).toHaveURL(/view=ignored/);

  // paging stays within the API's bounds
  expect((await request.get(`${API_URL}/api/v1/discovered?limit=201`, { headers })).status()).toBe(422);
  expect((await request.get(`${API_URL}/api/v1/discovered?offset=-1`, { headers })).status()).toBe(422);

  for (const m of macs) await request.delete(`${API_URL}/api/v1/discovered-systems/${m}`, { headers });
});
