import { randomUUID } from 'node:crypto';
import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders, healthyClusterInventory, login } from './helpers';

/** The cluster page's "Windows updates on this cluster": one button that keeps its place, a dialog that says what each
 *  choice does, and nothing sent before Save. Two buttons used to switch it with one click each and changed places, so
 *  a second click undid the first. */
test('when Windows updates may be installed on a cluster is chosen in a dialog, never with one click', async ({ page, request }) => {
  const headers = await getAuthHeaders();
  const tag = Date.now().toString(36).toUpperCase();
  const name = `E2E-CHOICE-${tag}`;
  const id = randomUUID();
  const nodes = [`CH${tag}A`, `CH${tag}B`];
  for (const node of nodes) {
    const res = await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname: node, nodeId: node, system: { os: { name: 'Microsoft Windows Server 2022 Standard' }, cluster: {
        member: true, state: 'member', name, nodes, s2d: false, error: null, inventory: healthyClusterInventory(name, nodes, false, id) } } } });
    expect(res.ok(), await res.text()).toBeTruthy();
  }

  const sent: string[] = [];
  page.on('request', (r) => { if (r.method() === 'PUT' && r.url().includes('/runs-only')) sent.push(r.postData() ?? ''); });
  await login(page);
  await page.goto(`/clusters/${id}`, { waitUntil: 'domcontentloaded' });
  const line = page.getByTestId('cluster-runs-only');
  const change = page.getByTestId('cluster-runs-only-change');
  const dialog = page.getByTestId('cluster-runs-only-dialog');
  // the default on every cluster, also without S2D
  await expect(line).toHaveAttribute('data-on', 'true');
  await expect(line).toContainText('(default)');
  await expect(page.getByTestId('cluster-runs-purpose')).toContainText('Software is installed with a deployment, without a cluster run');
  const place = await change.boundingBox();

  // a double click only opens the dialog, with two choices; Cancel changes nothing; the current choice cannot be saved
  await change.dblclick();
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole('radio')).toHaveCount(2);
  await expect(dialog.getByRole('radio', { name: /^Only with a cluster run/ })).toBeChecked();
  await expect(page.getByTestId('cluster-runs-only-save')).toBeDisabled();
  await dialog.getByRole('radio', { name: /^Without a cluster run/ }).check();
  await expect(dialog).toContainText('Emptying and restarting the nodes is then your manual work');
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(dialog).toBeHidden();
  expect(sent).toEqual([]);

  // opting out needs a reason: one request, and the button is where it was
  await change.click();
  await dialog.getByRole('radio', { name: /^Without a cluster run/ }).check();
  await expect(page.getByTestId('cluster-runs-only-save')).toBeDisabled();
  await page.getByTestId('cluster-runs-only-reason').fill('E2E: a cluster for tests');
  await page.getByTestId('cluster-runs-only-save').click();
  await expect(line).toHaveAttribute('data-on', 'false');
  await expect(line).toContainText('E2E: a cluster for tests');
  expect(sent).toHaveLength(1);
  expect(JSON.parse(sent[0])).toEqual({ on: false, reason: 'E2E: a cluster for tests' });
  const after = await change.boundingBox();
  expect([after!.x, after!.width]).toEqual([place!.x, place!.width]);

  // and back
  await change.click();
  await dialog.getByRole('radio', { name: /^Only with a cluster run/ }).check();
  await page.getByTestId('cluster-runs-only-save').click();
  await expect(line).toHaveAttribute('data-on', 'true');
  expect(JSON.parse(sent[1]).on).toBe(true);
});
