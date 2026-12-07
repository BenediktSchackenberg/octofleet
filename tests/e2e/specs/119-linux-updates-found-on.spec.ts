import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The Windows update list shows when each update was found; the Linux package list now does too: the
// time the node first reported that version ("-" when unknown, e.g. an agent without a release).
for (const scheme of ['light', 'dark'] as const) {
test(`Linux Updates tab: "Found on" per package (${scheme})`, async ({ page, request }) => {
  const stamp = `${scheme}-${Date.now()}`;
  const hostname = `e2e-linux-found-${stamp}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const updates = [
    { name: 'openssl', newVersion: '3.5.1-1ubuntu2.1', arch: 'amd64', repository: 'resolute-updates,resolute-security', security: true },
    { name: 'systemd', newVersion: '259.2-1ubuntu3.1', arch: 'amd64', repository: 'resolute-updates', security: false },
  ];
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'Ubuntu 26.04 LTS' } },
    updates: { packageManager: 'apt', totalUpdates: 2, securityUpdates: 1, release: { id: 'ubuntu', versionId: '26.04' }, updates },
  } })).ok()).toBeTruthy();
  const data = (await (await request.get(`${API_URL}/api/v1/inventory/linux/${hostname}`, { headers })).json()).data;
  const firstSeen = data.updates.updates.map((u: { first_seen_at: string | null }) => u.first_seen_at);
  expect(firstSeen.every((v: string | null) => v !== null)).toBeTruthy();

  await page.emulateMedia({ colorScheme: scheme });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const panel = page.getByRole('tabpanel').first();
  await expect(panel.getByRole('columnheader', { name: 'Found on' })).toBeVisible();
  // the date as the Windows column formats it (today, in the browser's locale); no "-"
  const row = panel.getByRole('row').filter({ hasText: 'openssl' });
  const year = await page.evaluate((iso) => new Date(iso).getFullYear().toString(), firstSeen[0]);
  await expect(row.getByRole('cell').last()).toContainText(year);
  await expect(row.getByRole('cell').last()).not.toHaveText('-');
  // several archives wrap inside the Source column instead of running into "Found on" (seen on a real node)
  const cells = row.getByRole('cell');
  const source = cells.nth(-2);
  await expect(source).toHaveText('resolute-updates, resolute-security');
  const [sourceBox, foundBox] = [await source.boundingBox(), await cells.last().boundingBox()];
  expect(sourceBox && foundBox && sourceBox.x + sourceBox.width <= foundBox.x + 1).toBeTruthy();
  const textWidth = await source.evaluate((el) => el.scrollWidth <= el.clientWidth + 1);
  expect(textWidth).toBeTruthy();
  await page.screenshot({ path: `screenshots/linux-updates-found-on-${scheme}.png` });
});
}

test('Linux Updates tab: "Found on" is "-" without a release (older agents)', async ({ page, request }) => {
  const hostname = `e2e-linux-found-old-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'Ubuntu 26.04 LTS' } },
    updates: { packageManager: 'apt', totalUpdates: 1, securityUpdates: 0, updates: [
      { name: 'curl', newVersion: '8.14.1-2', repository: 'resolute-updates', security: false }] },
  } })).ok()).toBeTruthy();
  await page.addInitScript(() => localStorage.setItem('locale', 'de'));
  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const panel = page.getByRole('tabpanel').first();
  await expect(panel.getByRole('columnheader', { name: 'Gefunden am' })).toBeVisible();
  await expect(panel.getByRole('row').filter({ hasText: 'curl' }).getByRole('cell').last()).toHaveText('-');
});
