import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// A group's Add devices searches on the server and pages (50 a page): the group's own members are not offered,
// the selection stays while the page changes, and the nodes are added (the dialog loaded every node before).
test('groups: add devices searches, pages and keeps the selection', async ({ page, request }) => {
  const prefix = `e2e-gadd-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const names = Array.from({ length: 55 }, (_, i) => `${prefix}-n${String(i).padStart(2, '0')}`);
  for (const n of names) {
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: { hostname: n, nodeId: n, hardware: { cpu: { name: 'Test CPU', cores: 2 } } } })).ok()).toBeTruthy();
  }
  const pick = await (await request.get(`${API_URL}/api/v1/nodes/pick`, { headers, params: { q: `${prefix}-n00`, limit: 1 } })).json();
  const gid = (await (await request.post(`${API_URL}/api/v1/groups`, { headers, data: { name: prefix } })).json()).group.id;
  try {
    await request.post(`${API_URL}/api/v1/groups/${gid}/members`, { headers, data: { nodeIds: [pick.nodes[0].id] } });
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    await page.goto(`/groups/${gid}`, { waitUntil: 'domcontentloaded' });
    await page.getByRole('button', { name: '+ Add devices' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByTestId('add-devices-search').fill(prefix);
    const list = dialog.getByTestId('add-devices-list');
    await expect(dialog).toContainText('1-50 of 54');            // n00 is a member already
    await expect(list).not.toContainText(`${prefix}-n00`);
    await list.getByRole('button', { name: new RegExp(`${prefix}-n01`) }).click();
    await dialog.getByRole('button', { name: 'Next' }).click();
    await expect(dialog).toContainText('51-54 of 54');
    await list.getByRole('button', { name: new RegExp(`${prefix}-n54`) }).click();
    await dialog.getByTestId('add-devices-search').fill(`${prefix}-n2`);   // a new search keeps the selection
    await expect(list.getByRole('button')).toHaveCount(10);
    await expect(dialog.getByTestId('add-devices-chosen')).toContainText('2 selected');
    await dialog.getByRole('button', { name: 'Add 2 devices' }).click();
    await expect(dialog).toBeHidden();
    const members = (await (await request.get(`${API_URL}/api/v1/groups/${gid}`, { headers })).json()).members as Array<{ hostname: string }>;
    expect(members.map((m) => m.hostname).sort()).toEqual([`${prefix}-n00`, `${prefix}-n01`, `${prefix}-n54`]);
  } finally {
    await request.delete(`${API_URL}/api/v1/groups/${gid}`, { headers, params: { confirm: "true" } });
    await page.evaluate(() => localStorage.removeItem('locale')).catch(() => {});
  }
});
