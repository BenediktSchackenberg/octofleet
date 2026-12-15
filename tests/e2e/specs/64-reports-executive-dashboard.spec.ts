import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Reports > Executive dashboard: the numbers of the dashboard (it said 0 critical CVEs next to a dashboard
// with 113), links to the lists they count, a trend that never draws missing days as zero, and the side
// menu marking Reports - not Deploy > Repository (/reports starts with /repo).
test('reports: executive dashboard numbers, trend and menu', async ({ page, request }) => {
  const headers = await getAuthHeaders();
  await request.get(`${API_URL}/api/v1/patches/fleet/summary`, { headers });
  const summary = await (await request.get(`${API_URL}/api/v1/dashboard/summary`, { headers })).json();

  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/reports', { waitUntil: 'domcontentloaded' });
  const board = page.getByTestId('executive-dashboard');
  await expect(board).toBeVisible();

  const row = (label: string) => board.locator('dl > div', { has: page.getByText(label, { exact: true }) });
  // the page groups thousands (formatNumber, English: 1,000)
  const num = (n: number) => n.toLocaleString('en-US');
  await expect(row('Total')).toContainText(num(summary.counts.total));
  await expect(row('Offline')).toContainText(num(summary.counts.offline));
  await expect(row('Critical CVEs')).toContainText(num(summary.vulnerabilities.critical));
  await expect(row('Critical CVEs').getByRole('link')).toHaveAttribute('href', '/vulnerabilities?tab=nodes&severity=critical');
  await expect(row('Active alerts')).toContainText(num(summary.alerts.active));

  // the trend: a chart of recorded days, or one line saying there is no history yet - never an empty chart
  const empty = page.getByTestId('trend-empty');
  const chart = page.getByTestId('trend-chart');
  await expect(empty.or(chart)).toBeVisible();

  // the side menu: Reports is the current page, Deploy (with Repository) is not active
  await expect(page.locator('[data-nav-group="Deploy"]')).not.toHaveAttribute('data-active', 'true');
  await expect(page.locator('a[href="/reports"][aria-current="page"]')).toHaveCount(1);
  await expect(page.locator('a[href="/repo"][aria-current="page"]')).toHaveCount(0);
  await page.evaluate(() => localStorage.removeItem('locale'));
});
