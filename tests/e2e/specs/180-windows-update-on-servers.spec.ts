import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders, login } from './helpers';

/** Settings -> Windows Update on servers: what each server has and what happens to it, on only after a confirmation; the
 *  node page warns and leaves the node out. */
test('servers without AUOptions 7 are listed, the node page warns, and nothing is on before the confirmation', async ({ page, request }) => {
  const headers = await getAuthHeaders();
  const tag = Date.now().toString(36);
  const ids: Record<string, string> = {};
  for (const [kind, value, origin] of [['gpo', 4, 'gpo'], ['own', 3, 'unknown'], ['ok', 7, 'unknown']] as const) {
    const name = `auo-${kind}-${tag}`;
    const res = await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: { hostname: name, nodeId: name,
      system: { os: { name: 'Microsoft Windows Server 2022 Standard', version: '10.0.20348', build: '20348.2849' } },
      security: { updateClient: { policies: [{ key: 'AU', name: 'AUOptions', value, origin }] } } } });
    expect(res.ok(), await res.text()).toBeTruthy();
    ids[kind] = (await (await request.get(`${API_URL}/api/v1/nodes/${name}`, { headers })).json()).id;
  }
  await login(page);
  await page.goto('/settings', { waitUntil: 'domcontentloaded' });
  await page.getByRole('link', { name: /Windows Update on servers/ }).click();
  await expect(page.getByTestId('au-options-fleet')).toHaveAttribute('data-on', 'false');

  await page.getByTestId('au-options-tab-policy').click();
  await page.getByRole('searchbox', { name: 'Search server' }).fill(tag);
  const row = page.getByTestId(`au-options-row-auo-gpo-${tag}`);
  await expect(row).toContainText('4 - installs by itself at a set time');
  await expect(row).toContainText('Change it there: Configure Automatic Updates, option 7');
  await expect(page).toHaveURL(new RegExp(`plan=policy&search=${tag}`));
  await expect(page.getByTestId(`au-options-row-auo-ok-${tag}`)).toHaveCount(0);

  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await page.waitForTimeout(500); // the colours fade
    await page.screenshot({ path: `screenshots/windows-update-servers-${scheme}.png`, fullPage: true });
  }

  // Cancel changes nothing; the confirmation names the number
  await page.getByTestId('au-options-turn').click();
  await expect(page.getByTestId('au-options-confirm')).toContainText(/Set AUOptions 7 on \d+ servers\?/);
  await page.waitForTimeout(300);
  await page.screenshot({ path: 'screenshots/windows-update-servers-confirm-dark.png' });
  await page.getByTestId('au-options-confirm-cancel').click();
  await expect(page.getByTestId('au-options-fleet')).toHaveAttribute('data-on', 'false');

  await row.getByRole('link').click();
  await expect(page).toHaveURL(new RegExp(`/nodes/${ids.gpo}`));
  await page.goto(`/nodes/${ids.gpo}?tab=updates`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('node-au-options-warning')).toContainText('Windows may install updates or restart it by itself');
  await page.screenshot({ path: 'screenshots/windows-update-node-dark.png' });
  // a Group Policy sets the value: there is nothing to leave out
  await expect(page.getByTestId('node-au-options-leave-out')).toHaveCount(0);
  await page.goto(`/nodes/${ids.own}?tab=updates`, { waitUntil: 'domcontentloaded' });
  await page.getByTestId('node-au-options-leave-out').click();
  await expect(page.getByTestId('node-au-options')).toHaveAttribute('data-plan', 'left_out');
  await page.goto(`/nodes/${ids.ok}?tab=updates&updates=client`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('tab', { name: 'Update client' })).toBeVisible();
  await expect(page.getByTestId('node-au-options')).toHaveCount(0);
});

// A search typed right after a tab was chosen keeps the tab, and the tab keeps the search, however slow the server is
test('the tab and the search both stay in the address when one follows the other at once', async ({ page }) => {
  await login(page);
  await page.goto('/settings/windows-update', { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('au-options-fleet')).toBeVisible();
  await page.route(/[?&]_rsc=/, async (route) => { await new Promise((r) => setTimeout(r, 1500)); await route.continue().catch(() => {}); });
  const search = page.getByRole('searchbox', { name: 'Search server' });
  await page.getByTestId('au-options-tab-policy').click();
  await search.fill('nothing-here');
  await expect(page).toHaveURL(/plan=policy&search=nothing-here$/, { timeout: 8000 });
  await page.waitForTimeout(2000);  // nothing late takes it away again
  await expect(page).toHaveURL(/plan=policy&search=nothing-here$/);
  // and the page shows what the address says
  await expect(page.getByTestId('au-options-tab-policy')).toHaveAttribute('data-state', 'active');
  await expect(page.getByText('No servers here.')).toBeVisible();
  await page.getByTestId('au-options-tab-right').click();
  await expect(page).toHaveURL(/plan=right&search=nothing-here$/);
  await expect(search).toHaveValue('nothing-here');
  await page.unrouteAll({ behavior: 'ignoreErrors' });
});
