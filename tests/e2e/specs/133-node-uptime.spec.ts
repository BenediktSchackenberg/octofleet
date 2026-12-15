import { test, expect, type APIRequestContext, type Page } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The node page counts the uptime on from the boot time instead of showing the text the agent sent
// with its last full inventory (which stayed "1m" for hours). Linux agents send the boot in UTC,
// Windows agents the node's local time; both without offset. The fixtures boot in the past and send
// the stale text "1m"; the browser clock then moves on and the uptime grows. Without a report for
// 5 minutes (a PC that is off) it counts only up to the last report.
const MIN = 60_000;
const BOOT_AGO = (2 * 1440 + 3 * 60 + 10) * MIN + 20_000;  // 2 d 3 h 10 min 20 s

/** "2026-12-12T08:15:00" - without offset, as the agents send it */
const naive = (ms: number) => new Date(ms).toISOString().slice(0, 19);

async function report(request: APIRequestContext, hostname: string, os: Record<string, unknown>) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os } } })).ok()).toBeTruthy();
}

async function open(page: Page, hostname: string, scheme: 'light' | 'dark', locale: string, now: number) {
  await page.clock.install({ time: now });
  await page.emulateMedia({ colorScheme: scheme });
  await page.addInitScript((l) => localStorage.setItem('locale', l), locale);
  await page.goto(`/nodes/${hostname}`, { waitUntil: 'domcontentloaded' });
  return page.getByTestId('node-uptime');
}

for (const scheme of ['light', 'dark'] as const) {
  test(`Node page: Linux uptime grows from the boot time, up to the last report when away (${scheme})`, async ({ page, request }) => {
    const hostname = `e2e-uptime-linux-${scheme}-${Date.now()}`;
    const now = Date.now();
    const boot = now - BOOT_AGO;
    await report(request, hostname, { name: 'Ubuntu 26.04 LTS', lastBootTime: naive(boot),
      uptimeHours: 0.02, uptimeFormatted: '1m' });

    const uptime = await open(page, hostname, scheme, 'en', now);
    await expect(uptime).toHaveText('2d 3h 10m');
    // a minute on, the page renders again without a reload
    await page.clock.fastForward('03:00');
    await expect(uptime).toHaveText('2d 3h 13m');
    // no report for 5 minutes: up to the last report, said so
    await page.clock.fastForward('10:00');
    await expect(uptime).toHaveText('2d 3h 10m until the last report');
  });

  // Windows: the node's local time (here UTC+05:30); the offset follows from reportedAt - uptimeHours
  test(`Node page: Windows uptime from the local boot time, in German and Spanish (${scheme})`, async ({ page, request }) => {
    const hostname = `e2e-uptime-win-${scheme}-${Date.now()}`;
    const now = Date.now();
    const boot = now - BOOT_AGO;
    await report(request, hostname, { name: 'Microsoft Windows 11 Pro', lastBootTime: naive(boot + 330 * MIN),
      uptimeHours: Math.round(BOOT_AGO / 36_000) / 100, uptimeFormatted: '1m' });

    const uptime = await open(page, hostname, scheme, 'de', now);
    await expect(uptime).toHaveText('2 T. 3 Std. 10 Min.');
    await page.clock.fastForward('02:00');
    await expect(uptime).toHaveText('2 T. 3 Std. 12 Min.');

    // init scripts run in order: this one wins over the German one on the reload
    await page.addInitScript(() => localStorage.setItem('locale', 'es'));
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(uptime).toHaveText(/^2 d 3 h 1[0-2] min$/);
  });
}

// No boot time (an old agent): the agent's own text, as before
test('Node page: without a boot time the agent\'s uptime text stays', async ({ page, request }) => {
  const hostname = `e2e-uptime-none-${Date.now()}`;
  await report(request, hostname, { name: 'Microsoft Windows 11 Pro', uptimeFormatted: '5d 1h 2m' });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${hostname}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByText('5d 1h 2m', { exact: true })).toBeVisible();
  await expect(page.getByTestId('node-uptime')).toHaveCount(0);
});
