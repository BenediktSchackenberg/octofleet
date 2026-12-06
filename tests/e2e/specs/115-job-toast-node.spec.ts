import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// A job's result popup can outlive the node page it was started on (the user opens another node
// meanwhile), so it names its node in the title, links to the node and the job, and stays long
// enough to be read (it vanished after 4 s and named no node).
for (const scheme of ['dark', 'light'] as const) {
test(`job result popup (${scheme}): names the node, links to node and job, stays readable`, async ({ page, request }) => {
  const hostname = `e2e-toast-${scheme}-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'Ubuntu 26.04 LTS' } },
    updates: { packageManager: 'apt', totalUpdates: 1, securityUpdates: 0, updates: [
      { name: 'systemd', newVersion: '259.2-1ubuntu3.1', repository: 'resolute-updates', security: false },
    ] } } })).ok()).toBeTruthy();

  // No agent answers in the test: the job's state comes back as finished
  await page.route(/\/api\/v1\/jobs\/[0-9a-f-]{36}$/, (route) => route.request().method() === 'GET'
    ? route.fulfill({ json: { instances: [{ status: 'success', stdout: 'Update search finished' }] } })
    : route.continue());

  await page.emulateMedia({ colorScheme: scheme });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });
  await expect(page).toHaveURL(/\/nodes\/[0-9a-f-]{36}/);
  const nodeUuid = page.url().match(/\/nodes\/([0-9a-f-]{36})/)![1];

  const created = page.waitForResponse((r) => r.url().endsWith('/api/v1/jobs') && r.request().method() === 'POST');
  await page.getByRole('button', { name: /Search for updates/ }).click();
  const jobId = (await (await created).json()).id as string;

  const popup = page.locator('[data-sonner-toast]').filter({ hasText: 'Update search finished' });
  await expect(popup).toContainText(`${hostname}: Update search finished`, { timeout: 15_000 });
  await expect(popup.getByRole('link', { name: 'Open node' })).toHaveAttribute('href', `/nodes/${nodeUuid}?tab=updates`);
  await expect(popup.getByRole('link', { name: 'Open job' })).toHaveAttribute('href', `/jobs/${jobId}`);
  await page.screenshot({ path: `screenshots/job-toast-${scheme}.png` });

  // still there after sonner's default of 4 s
  await page.waitForTimeout(6_000);
  await expect(popup).toBeVisible();

  // the job page keeps the result after the popup is gone
  await popup.getByRole('link', { name: 'Open job' }).click();
  await expect(page).toHaveURL(new RegExp(`/jobs/${jobId}$`));
});
}
