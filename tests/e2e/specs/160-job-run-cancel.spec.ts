import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// C8-17: a cancel per run on the job page. A run that has not started: the dialog says it is cancelled and never handed
// out; a running installation: the dialog says the agent finishes the Windows Update step it is in and installs nothing
// more (an older agent finishes), and the run then shows "Cancel requested by ...".
for (const scheme of ['light', 'dark'] as const) {
test(`cancel one run (${scheme}): dialog, reason, cancelled / cancel requested`, async ({ page, request }) => {
  const tag = `${scheme}-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const hosts = [`e2e-runcancel-a-${tag}`, `e2e-runcancel-b-${tag}`];
  const ids: string[] = [];
  for (const hostname of hosts) {
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' } } } })).ok()).toBeTruthy();
    ids.push((await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json()).id);
  }
  const kb = `KB59${Math.floor(10000 + Math.random() * 89999)}`;
  expect((await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers, data: { node_id: hosts[0],
    scan: { status: 'succeeded' }, patches: [{ kb_id: kb, title: `2026-12 Cumulative Update (${kb})`, severity: 'critical', category: 'security' }] } })).ok()).toBeTruthy();
  const catalog = await (await request.get(`${API_URL}/api/v1/patches/catalog?search=${kb}`, { headers })).json();
  const patchId = catalog.items.find((p: { kb_id: string }) => p.kb_id === kb).id as string;
  expect((await request.patch(`${API_URL}/api/v1/patches/catalog/${patchId}/approve`, { headers })).ok()).toBeTruthy();

  const created = await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
    name: `Install ${kb}`, targetType: 'device', targetId: ids[0], commandType: 'patch_install', commandData: { kb_ids: [kb] } } });
  expect(created.ok()).toBeTruthy();
  const jobId = (await created.json()).id as string;
  // a second run of the same job on node b, started by its agent
  const second = await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
    name: `Install ${kb} on b`, targetType: 'device', targetId: ids[1], commandType: 'patch_install', commandData: { kb_ids: [kb] } } });
  const secondId = (await second.json()).id as string;
  const polled = await (await request.get(`${API_URL}/api/v1/jobs/pending/${hosts[1]}`, { headers })).json();
  const running = polled.jobs.find((j: { jobId: string }) => j.jobId === secondId).instanceId as string;
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${running}/start`, { headers })).ok()).toBeTruthy();

  await page.emulateMedia({ colorScheme: scheme });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));

  // not started: cancelled
  await page.goto(`/jobs/${jobId}`, { waitUntil: 'domcontentloaded' });
  const row = page.getByRole('row').filter({ hasText: hosts[0] });
  await row.getByTestId('run-cancel').click();
  const dialog = page.getByTestId('run-cancel-dialog');
  await expect(dialog).toContainText(`Cancel the run on ${hosts[0]}?`);
  await expect(dialog).toContainText('never handed out afterwards');
  await dialog.getByRole('textbox').fill('wrong ring');
  await page.screenshot({ path: `screenshots/job-run-cancel-dialog-${scheme}.png` });
  await dialog.getByTestId('run-cancel-confirm').click();
  await expect(page.locator('[data-sonner-toast]').filter({ hasText: `${hosts[0]}: run cancelled` })).toBeVisible({ timeout: 15_000 });
  await expect(row).toContainText(/cancelled/i);
  await expect(row.getByTestId('run-cancel')).toHaveCount(0);

  // running installation: cancel requested
  await page.goto(`/jobs/${secondId}`, { waitUntil: 'domcontentloaded' });
  const runRow = page.getByRole('row').filter({ hasText: hosts[1] });
  await runRow.getByTestId('run-cancel').click();
  const runDialog = page.getByTestId('run-cancel-dialog');
  await expect(runDialog).toContainText('finishes the Windows Update step it is in');
  await expect(runDialog).toContainText('An agent without this feature');
  await runDialog.getByTestId('run-cancel-confirm').click();
  await expect(page.locator('[data-sonner-toast]').filter({ hasText: `${hosts[1]}: cancel requested` })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId('run-cancel-requested')).toContainText('Cancel requested by');
  await expect(runRow).toContainText(/running/i);
  await expect(runRow.getByTestId('run-cancel')).toHaveCount(0);
  await page.screenshot({ path: `screenshots/job-run-cancel-requested-${scheme}.png` });
});
}
