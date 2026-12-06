import { test, expect, type APIRequestContext } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// "Install updates" showed its spinner only on the page that started the job: after leaving the node
// page and coming back (or in another tab, for another user) it said "Install updates" again while the
// installation still ran. The state now comes from the server's open patch_install runs.

async function agentStarts(request: APIRequestContext, headers: Record<string, string>, agentId: string, jobId: string) {
  const polled = await (await request.get(`${API_URL}/api/v1/jobs/pending/${agentId}`, { headers })).json();
  const instanceId = polled.jobs.find((j: { jobId: string }) => j.jobId === jobId).instanceId as string;
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${instanceId}/start`, { headers })).ok()).toBeTruthy();
  return instanceId;
}

for (const scheme of ['light', 'dark'] as const) {
test(`Linux node: a running installation stays on the Updates tab until its result (${scheme})`, async ({ page, request }) => {
  test.setTimeout(120_000);
  const tag = `${scheme}-${Date.now()}`;
  const hostname = `e2e-install-state-${tag}`;
  const agentId = `agent-${hostname}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: agentId, system: { os: { name: 'Ubuntu 26.04 LTS' } },
    updates: { packageManager: 'apt', totalUpdates: 2, securityUpdates: 0, release: { id: `e2e${tag}`, versionId: '1' }, updates: [
      { name: 'openssl', newVersion: '3.5.1-1', arch: 'amd64', installedVersion: '3.5.0-1', repository: 'e2e-updates', security: false },
      { name: 'curl', newVersion: '8.14.1-2', arch: 'amd64', installedVersion: '8.14.1-1', repository: 'e2e-updates', security: false },
    ] } } })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${agentId}`, { headers })).json();

  // the installation is started elsewhere (another tab, another user): only the server knows it
  const created = await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
    name: 'Install updates: openssl', targetType: 'device', targetId: node.id, commandType: 'patch_install',
    commandData: { packages: ['openssl'], approveForNode: true, timeout: 3600 } } });
  expect(created.ok(), await created.text()).toBeTruthy();
  const jobId = (await created.json()).id as string;
  const instanceId = await agentStarts(request, headers, agentId, jobId);

  await page.emulateMedia({ colorScheme: scheme });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${node.id}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const busy = page.getByRole('button', { name: 'Installing…', exact: true });
  await expect(busy).toBeVisible({ timeout: 20_000 });
  await expect(busy).toBeDisabled();
  await expect(page.getByRole('link', { name: 'Open job' })).toHaveAttribute('href', `/jobs/${jobId}`);
  // the row the installation works on says so; the other does not
  const row = (version: string) => page.getByRole('row').filter({ hasText: version });
  await expect(row('3.5.1-1').getByTestId('update-installing')).toHaveText('Installing');
  await expect(row('8.14.1-2').getByTestId('update-installing')).toHaveCount(0);
  await page.screenshot({ path: `screenshots/node-install-state-linux-${scheme}.png` });

  // leave the page and come back: still installing
  await page.goto('/nodes', { waitUntil: 'domcontentloaded' });
  await page.goto(`/nodes/${node.id}?tab=updates`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('button', { name: 'Installing…', exact: true })).toBeDisabled({ timeout: 20_000 });

  // the agent reports: the page notices at its next read (30 s) and offers the installation again
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${instanceId}/result`, { headers, data: {
    status: 'success', exitCode: 0, stdout: 'Installed updates: 1 of 1' } })).ok()).toBeTruthy();
  await expect(page.getByRole('button', { name: 'Install updates', exact: true })).toBeEnabled({ timeout: 45_000 });
  await expect(page.getByRole('link', { name: 'Open job' })).toHaveCount(0);
  await expect(page.getByTestId('update-installing')).toHaveCount(0);
});
}

test('Windows node: an installation the agent has not fetched yet shows as waiting, with its updates', async ({ page, request }) => {
  const hostname = `e2e-install-state-win-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows 11 Pro' } } } })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();
  const n = Date.now() % 100000;
  const [kbA, kbB] = [`KB56${String(n).padStart(5, '0')}`, `KB55${String(n).padStart(5, '0')}`];
  expect((await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers, data: { node_id: hostname,
    scan: { status: 'succeeded' }, patches: [
      { kb_id: kbA, title: `Cumulative Update (${kbA})`, severity: 'critical', category: 'security' },
      { kb_id: kbB, title: `Servicing Stack Update (${kbB})`, severity: 'important', category: 'security' }] } })).ok()).toBeTruthy();
  const created = await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
    name: `Install updates: ${kbA}`, targetType: 'device', targetId: node.id, commandType: 'patch_install',
    commandData: { kb_ids: [kbA], approveForNode: true, timeout: 1800 } } });
  expect(created.ok(), await created.text()).toBeTruthy();
  const jobId = (await created.json()).id as string;

  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${node.id}?tab=updates`, { waitUntil: 'domcontentloaded' });
  // pending: the agent has not fetched it yet
  await expect(page.getByRole('button', { name: 'Installing… (waiting for the agent)' })).toBeDisabled({ timeout: 20_000 });
  await expect(page.getByRole('button', { name: /Search for updates/ })).toBeDisabled();
  await expect(page.getByRole('link', { name: 'Open job' })).toHaveAttribute('href', `/jobs/${jobId}`);
  const updates = page.getByTestId('available-updates');
  await expect(updates.getByRole('row').filter({ hasText: kbA }).getByTestId('update-installing')).toBeVisible();
  await expect(updates.getByRole('row').filter({ hasText: kbB }).getByTestId('update-installing')).toHaveCount(0);

  // cancelled: nothing runs any more - the page offers the installation again after a reload
  expect((await request.delete(`${API_URL}/api/v1/jobs/${jobId}`, { headers })).ok()).toBeTruthy();
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('button', { name: /Install updates/ })).toBeEnabled({ timeout: 20_000 });
});
