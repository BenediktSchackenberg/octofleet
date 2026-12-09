import { test, expect, type APIRequestContext } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The Performance tab's badge tells the state of the tab's data (live stream, history, paused),
// never "Offline": the node's own state is in the page header. A history range closes the live
// stream, which once turned the badge into a red "Offline" next to the header's "Online".

async function push(request: APIRequestContext, hostname: string) {
  const response = await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers: { ...(await getAuthHeaders()), 'Content-Type': 'application/json' },
    data: { hostname, nodeId: hostname, system: { os: { name: 'Ubuntu 24.04 LTS', version: '24.04' } } },
  });
  expect(response.ok()).toBeTruthy();
}

test('Performance tab badge: Live, History for a range, Paused - never Offline', async ({ page, request }) => {
  const hostname = `e2e-perf-badge-${Date.now()}`;
  await push(request, hostname);

  await page.goto(`/nodes/${hostname}`, { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  const tab = page.getByRole('tab', { name: /^Performance$/ });
  await expect(tab).toBeVisible();
  await tab.click();

  const badge = page.getByTestId('perf-stream-badge');
  // Live range: the stream to the server (Live, or Connecting while it opens)
  await expect(badge).toHaveAttribute('data-state', /^(live|connecting)$/);

  // A history range: neutral "History", no "Offline", Pause has nothing to pause
  await page.getByRole('button', { name: '24h', exact: true }).click();
  await expect(badge).toHaveAttribute('data-state', 'history');
  await expect(badge).toHaveText('History');
  await expect(page.getByRole('button', { name: 'Pause' })).toBeDisabled();

  await page.getByRole('button', { name: '7d', exact: true }).click();
  await expect(badge).toHaveAttribute('data-state', 'history');

  // Back to Live, then paused: neutral "Paused"
  await page.getByRole('button', { name: 'Live', exact: true }).click();
  await expect(badge).toHaveAttribute('data-state', /^(live|connecting)$/);
  await page.getByRole('button', { name: 'Pause' }).click();
  await expect(badge).toHaveAttribute('data-state', 'paused');
  await expect(badge).toHaveText('Paused');
  await page.getByRole('button', { name: 'Resume' }).click();
  await expect(badge).toHaveAttribute('data-state', /^(live|connecting)$/);
});
