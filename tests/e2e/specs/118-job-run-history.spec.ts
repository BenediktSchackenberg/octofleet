import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Every step of a run is recorded on the server (job_logs: started, completed, retried, cancelled ...),
// but no page showed it. The opened run now has a History list, read only when the run is opened.
for (const scheme of ['light', 'dark'] as const) {
test(`job page: an opened run shows its history (${scheme})`, async ({ page, request }) => {
  const stamp = `${scheme}-${Date.now()}`;
  const hosts = [`e2e-history-a-${stamp}`, `e2e-history-b-${stamp}`];
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const groupRes = await request.post(`${API_URL}/api/v1/groups`, { headers, data: { name: `e2e-history-${stamp}` } });
  expect(groupRes.ok(), await groupRes.text()).toBeTruthy();
  const groupId = (await groupRes.json()).group.id as string;
  const nodeIds: string[] = [];
  for (const hostname of hosts) {
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, hardware: { cpu: { name: 'Test CPU', cores: 2 }, ram: { totalGB: 4 } } } })).ok()).toBeTruthy();
    nodeIds.push((await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json()).id);
  }
  expect((await request.post(`${API_URL}/api/v1/groups/${groupId}/members`, { headers, data: { nodeIds } })).ok()).toBeTruthy();
  const created = await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
    name: `History check ${stamp}`, targetType: 'group', targetId: groupId, commandType: 'script', commandData: { script: 'echo hi' } } });
  expect(created.ok(), await created.text()).toBeTruthy();
  const jobId = (await created.json()).id as string;

  // node a: the agent runs it and reports exit code 0; node b has not fetched it yet
  const polled = await (await request.get(`${API_URL}/api/v1/jobs/pending/${hosts[0]}`, { headers })).json();
  const instanceId = polled.jobs.find((j: { jobId: string }) => j.jobId === jobId).instanceId as string;
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${instanceId}/start`, { headers })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${instanceId}/result`, { headers, data: {
    status: 'success', exitCode: 0, stdout: 'hi' } })).ok()).toBeTruthy();

  const historyReads: string[] = [];
  page.on('request', (r) => { if (/\/api\/v1\/jobs\/[^/]+\/instances\/[^/]+\/logs/.test(r.url())) historyReads.push(r.url()); });
  await page.emulateMedia({ colorScheme: scheme });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/jobs/${jobId}`, { waitUntil: 'domcontentloaded' });
  const row = page.getByRole('row').filter({ hasText: hosts[0] });
  await expect(row).toBeVisible({ timeout: 15_000 });
  // closed runs: no history is read
  await page.waitForTimeout(1_000);
  expect(historyReads).toEqual([]);

  await row.click();
  const history = page.getByTestId('run-history');
  await expect(history.getByRole('heading', { name: 'History' })).toBeVisible();
  const lines = history.getByRole('listitem');
  await expect(lines).toHaveCount(2);
  await expect(lines.nth(0)).toContainText('Job execution started');
  await expect(lines.nth(0)).toContainText('Info');
  await expect(lines.nth(1)).toContainText('Job completed: exit_code=0');
  // only the opened run's history, read once
  expect(historyReads).toHaveLength(1);
  expect(historyReads[0]).toContain(`/jobs/${jobId}/instances/${instanceId}/logs`);
  await page.screenshot({ path: `screenshots/job-run-history-${scheme}.png` });

  // the other run: nothing recorded yet
  await page.getByRole('row').filter({ hasText: hosts[1] }).click();
  await expect(page.getByTestId('run-history')).toContainText('No steps recorded yet.');
});
}
