import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// An installation made in the Patch Explorer: its history, its details and the list of deployments follow what the node's agent
// reports. Before, all three said "Pending" and 0 % for ever.
test('patch explorer: a finished installation is shown as completed', async ({ page, request }) => {
  const tag = `${Date.now()}`;
  const host = `e2e-explorer-${tag}`, name = `E2E explorer ${tag}`;
  const kbs = [`KB54${tag.slice(-5)}`, `KB53${tag.slice(-5)}`];
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const send = async (method: 'get' | 'post' | 'patch', path: string, data?: unknown) => {
    const r = await request[method](`${API_URL}/api/v1${path}`, { headers, data });
    expect(r.ok(), `${method} ${path}: ${r.status()}`).toBeTruthy();
    return r.json();
  };
  await send('post', '/inventory/full', { hostname: host, nodeId: host, system: { os: { name: 'Microsoft Windows Server 2025 Standard' } } });
  await send('post', '/patches/scan-results', { node_id: host, scan: { status: 'succeeded' },
    patches: kbs.map((kb) => ({ kb_id: kb, title: `Example update (${kb})`, severity: 'critical', category: 'security' })) });
  for (const kb of kbs) {
    const entry = (await send('get', `/patches/catalog?search=${kb}`)).items.find((p: { kb_id: string }) => p.kb_id === kb);
    await send('patch', `/patches/catalog/${entry.id}/approve`);
  }
  const node = await send('get', `/nodes/${host}`);
  const software = (await send('get', `/patches/explorer/node/${node.id}/software`)).software as { id: string; kb_id: string | null }[];
  await send('post', '/patches/explorer/deploy', { name, updates: software.filter((s) => s.kb_id).map((s) => ({ node_id: node.id, update_id: s.id })) });

  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  const open = async () => {
    await page.goto('/patches/explorer', { waitUntil: 'domcontentloaded' });
    await page.getByRole('button', { name: 'History' }).click();
    const entry = page.getByRole('button', { name: new RegExp(name) });
    await expect(entry).toBeVisible({ timeout: 30000 });
    return entry;
  };
  await expect(await open()).toContainText('Pending');

  // the agent: fetches the job, starts it, installed one update, the other one had been replaced
  const job = (await send('get', `/jobs/pending/${host}`)).jobs.find((j: { commandType: string }) => j.commandType === 'patch_install');
  await send('post', `/jobs/instances/${job.instanceId}/start`);
  await send('post', `/jobs/instances/${job.instanceId}/result`, { success: true, exitCode: 0, stdout: `=== MAIN COMMAND ===\n${JSON.stringify({
    installed: [kbs[0]], failed: [], reboot_required: false, outcomes: { [kbs[0]]: { outcome: 'installed' }, [kbs[1]]: { outcome: 'replaced' } } })}` });

  const entry = await open();
  await expect(entry).toContainText('Completed');
  await entry.click();
  await expect(page.getByRole('heading', { name })).toBeVisible();
  await expect(page.getByText('2/2', { exact: true })).toBeVisible();
  await page.goto('/patches?tab=deployments', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('row', { name: new RegExp(name) })).toContainText(/completed/i, { timeout: 30000 });
});
