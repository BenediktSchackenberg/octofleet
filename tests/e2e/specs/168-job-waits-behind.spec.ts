import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// C8-16: the agent runs one job of a node at a time. A PowerShell job sent while an update installation runs on the node
// says on its run, in the node's job list and in the job list why it waits and behind which job (since when); the note
// is gone once the installation ended. The agent is simulated through the agent API. Light and dark.
for (const scheme of ['light', 'dark'] as const) {
test(`a job behind a running installation says which and since when (${scheme})`, async ({ page, request }) => {
  const stamp = `${scheme}-${Date.now()}`;
  const hostname = `e2e-q-${stamp}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2022 Standard' } } } })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();
  // an update the node's search found, approved (installations name only approved updates)
  const kb = `KB${String(Date.now()).slice(-7)}`;
  expect((await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers, data: {
    node_id: hostname, scan: { status: 'succeeded', source: 'wsus' },
    patches: [{ kb_id: kb, title: `2026-12 Cumulative Update (${kb})`, category: 'security', severity: 'Critical',
                update_id: crypto.randomUUID() }] } })).ok()).toBeTruthy();
  const catalog = await (await request.get(`${API_URL}/api/v1/patches/catalog?search=${kb}`, { headers })).json();
  const entry = catalog.items.find((p: { kb_id: string }) => p.kb_id === kb);
  expect((await request.patch(`${API_URL}/api/v1/patches/catalog/${entry.id}/approve`, { headers })).ok()).toBeTruthy();

  const create = async (name: string, commandType: string, commandData: object) => {
    const r = await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
      name, targetType: 'device', targetId: node.id, commandType, commandData } });
    expect(r.ok()).toBeTruthy();
    return String((await r.json()).id);
  };
  const install = await create(`Updates ${stamp}`, 'patch_install', { kb_ids: [kb], reboot_policy: 'no_reboot' });
  // the agent fetches the installation and starts it
  const poll = await (await request.get(`${API_URL}/api/v1/jobs/pending/${hostname}`, { headers })).json();
  const handed = poll.jobs.find((j: { jobId: string }) => String(j.jobId) === install);
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${handed.instanceId}/start`, { headers })).ok()).toBeTruthy();
  const script = await create(`Read services ${stamp}`, 'powershell', { command: 'Get-Service' });

  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));

  // the job's run: behind which job, on which node, since when - and the link to that job
  await page.goto(`/jobs/${script}`, { waitUntil: 'domcontentloaded' });
  const line = page.getByTestId('job-waits-behind');
  await expect(line).toContainText(`Waits behind Install updates "Updates ${stamp}" on ${hostname}, running since `);
  await expect(line).toContainText('the agent runs one job at a time');
  await expect(line).toHaveAttribute('data-behind', install);
  await expect(line).toHaveClass(/text-amber-700/);
  await expect(line.getByRole('link', { name: 'Open that job' })).toHaveAttribute('href', `/jobs/${install}`);
  await page.getByRole('row').filter({ hasText: hostname }).screenshot({ path: `screenshots/job-waits-behind-run-${scheme}.png` });

  // the node's job list: the reason as the run's result
  await page.goto(`/jobs?node=${node.id}`, { waitUntil: 'domcontentloaded' });
  const row = page.getByRole('row').filter({ hasText: `Read services ${stamp}` });
  await expect(row.getByTestId('job-waits-behind')).toContainText(`Waits behind Install updates "Updates ${stamp}"`);
  await row.screenshot({ path: `screenshots/job-waits-behind-node-jobs-${scheme}.png` });

  // the job list: the count
  await page.goto(`/jobs?q=${encodeURIComponent(`Read services ${stamp}`)}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('job-behind-count')).toContainText('1 waiting behind another job of their node');

  // the installation ends: the note is gone
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${handed.instanceId}/result`, { headers, data: {
    success: true, status: 'success', exitCode: 0, stdout: '', stderr: '' } })).ok()).toBeTruthy();
  await page.goto(`/jobs/${script}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('row').filter({ hasText: hostname })).toBeVisible();
  await expect(page.getByTestId('job-waits-behind')).toHaveCount(0);
});
}

test('the note in German', async ({ page, request }) => {
  const stamp = `de-${Date.now()}`;
  const hostname = `e2e-q-${stamp}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2022 Standard' } } } })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();
  const create = async (name: string, commandType: string) => {
    const r = await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
      name, targetType: 'device', targetId: node.id, commandType, commandData: {} } });
    expect(r.ok()).toBeTruthy();
    return String((await r.json()).id);
  };
  const first = await create(`Inventar ${stamp}`, 'inventory');
  const poll = await (await request.get(`${API_URL}/api/v1/jobs/pending/${hostname}`, { headers })).json();
  const handed = poll.jobs.find((j: { jobId: string }) => String(j.jobId) === first);
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${handed.instanceId}/start`, { headers })).ok()).toBeTruthy();
  const second = await create(`Zweiter ${stamp}`, 'inventory');
  await page.addInitScript(() => localStorage.setItem('locale', 'de'));
  await page.goto(`/jobs/${second}`, { waitUntil: 'domcontentloaded' });
  const line = page.getByTestId('job-waits-behind');
  await expect(line).toContainText(`Wartet hinter Inventar erfassen "Inventar ${stamp}" auf ${hostname}, läuft seit `);
  await expect(line.getByRole('link', { name: 'Diesen Job öffnen' })).toHaveAttribute('href', `/jobs/${first}`);
});
