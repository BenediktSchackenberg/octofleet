import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders, answerConfirm } from './helpers';

// Cancel job used to leave running runs running (the agent was restarted, no result ever came): the page
// reloaded and nothing had changed. Now a running run is marked cancelled with a note, and a popup says
// how many runs were cancelled and how many of them the agent already had.
for (const scheme of ['light', 'dark'] as const) {
test(`cancel a job with a running run (${scheme}): popup and cancelled state`, async ({ page, request }) => {
  const hostname = `e2e-cancel-${scheme}-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, hardware: { cpu: { name: 'Test CPU', cores: 2 }, ram: { totalGB: 4 } } } })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();

  const created = await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
    name: 'Long maintenance script', targetType: 'device', targetId: node.id, timeoutSeconds: 900,
    commandType: 'script', commandData: { script: 'Start-Sleep 600' } } });
  expect(created.ok()).toBeTruthy();
  const jobId = (await created.json()).id as string;

  // the agent picks the job up and starts it, then is restarted: no result comes
  const polled = await (await request.get(`${API_URL}/api/v1/jobs/pending/${hostname}`, { headers })).json();
  const instanceId = polled.jobs.find((j: { jobId: string }) => j.jobId === jobId).instanceId as string;
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${instanceId}/start`, { headers })).ok()).toBeTruthy();

  await page.emulateMedia({ colorScheme: scheme });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/jobs/${jobId}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Long maintenance script' })).toBeVisible({ timeout: 15_000 });

  await page.getByRole('button', { name: 'Cancel job' }).click();
  const confirmText = await answerConfirm(page, 'job-cancel-confirm', true, 'Cancel the job Long maintenance script?');

  const popup = page.locator('[data-sonner-toast]').filter({ hasText: 'Job cancelled' });
  await expect(popup).toContainText('Job cancelled: 1 run, already with the agent', { timeout: 15_000 });
  await expect(popup).toContainText('The agent may still run what it already has');
  expect(confirmText).toContain('the agent may still run them');

  // the run: cancelled, with the server's note under it
  const row = page.getByRole('row').filter({ hasText: hostname });
  await expect(row).toContainText(/cancelled/i);
  await expect(page.getByText(/Cancelled after the agent received it\. The server cannot stop the agent/)).toBeVisible();
  // nothing is open any more: the job can be deleted
  await expect(page.getByRole('button', { name: 'Delete' })).toBeVisible();
  await page.screenshot({ path: `screenshots/job-cancel-running-${scheme}.png` });
});
}
