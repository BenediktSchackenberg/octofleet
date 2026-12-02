import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The Tasks page's "Offline nodes" is the dashboard's count (node_status.py: no contact for an hour), read
// from the server's counts - not by loading the whole node list (10,000 rows every minute) and counting
// in the browser.
test('Tasks: offline nodes as on the dashboard, without loading the node list', async ({ page, request }) => {
  const headers = await getAuthHeaders();
  const lists: string[] = [];
  page.on('request', (r) => { if (/\/api\/v1\/nodes(\?|$)/.test(r.url())) lists.push(r.url()); });

  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/tasks', { waitUntil: 'domcontentloaded' });
  const fleet = page.getByRole('heading', { name: 'Fleet state' }).locator('..');
  const offline = fleet.locator('dl > div', { has: page.getByText('Offline nodes', { exact: true }) });
  await expect(offline).not.toContainText('…');

  const summary = await (await request.get(`${API_URL}/api/v1/dashboard/summary`, { headers })).json();
  const count: number = summary.counts.offline;
  if (count === 0) await expect(offline).toContainText('None');
  else await expect(offline).toContainText(new RegExp(`\\b${count}\\b`));
  expect(lists).toEqual([]);
  await page.evaluate(() => localStorage.removeItem('locale'));
});
