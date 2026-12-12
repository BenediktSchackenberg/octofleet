import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Operate -> Patches -> Catalog: select several updates (or all that match the filter, also the ones
// not loaded yet) and approve, exclude or withdraw them at once. Each bulk action shows the server's
// dry run first (what changes, what it stops) and then changes all of them in one request.
for (const scheme of ['light', 'dark'] as const) {
test(`Patches: bulk actions on a selection and on all matching updates (${scheme})`, async ({ page, request }) => {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const tag = `e2ebulk${scheme}${Date.now()}`;
  const host = `${tag}-node`;
  const base = 100000 + Math.floor(Math.random() * 800) * 1000;
  const kbs = Array.from({ length: 105 }, (_, i) => `KB7${String(base + i).padStart(6, '0')}`);
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: host, nodeId: host, system: { os: { name: 'Microsoft Windows 11 Pro' } } } })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${host}`, { headers })).json();
  expect((await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers, data: {
    node_id: host, scan: { status: 'succeeded' },
    patches: kbs.map((kb, i) => ({ kb_id: kb, title: `${tag} update ${i}`, severity: 'important', category: 'security' })) } })).ok()).toBeTruthy();
  const catalog = async () => {
    const items: Array<{ id: string; kb_id: string; is_approved: boolean; is_excluded: boolean }> = [];
    for (let offset = 0; ; offset += 100) {
      const page = await (await request.get(`${API_URL}/api/v1/patches/catalog?search=${tag}&limit=100&offset=${offset}`, { headers })).json();
      items.push(...page.items);
      if (offset + 100 >= page.total) return items;
    }
  };
  const entries = await catalog();
  expect(entries).toHaveLength(105);
  // the first two of the list's first page approved, with a queued installation (the node page's "Install")
  const [newest, second] = entries;
  for (const e of [newest, second]) {
    expect((await request.patch(`${API_URL}/api/v1/patches/catalog/${e.id}/approve`, { headers })).ok()).toBeTruthy();
  }
  const job = await (await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
    name: 'Install', targetType: 'device', targetId: node.id, commandType: 'patch_install', commandData: { kb_ids: [newest.kb_id] } } })).json();

  const bulkRequests: string[] = [];
  page.on('request', (r) => { if (r.url().includes('/patches/catalog/bulk')) bulkRequests.push(r.postData() ?? ''); });
  await page.emulateMedia({ colorScheme: scheme });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/patches', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Patch management' })).toBeVisible();
  await page.getByTestId('patches-search').fill(tag);
  await expect(page.getByTestId('patch-shown')).toHaveText('100 of 105 updates shown');

  // two ticked rows: withdraw their approval, with the count of what it stops
  const bar = page.getByTestId('patch-bulk-bar');
  await expect(bar).toHaveCount(0);
  for (const kb of [newest.kb_id, second.kb_id]) await page.getByTestId(`patch-row-${kb}`).getByRole('checkbox').check();
  await expect(page.getByTestId('patch-bulk-count')).toHaveText('2 selected');
  await page.getByTestId('patch-bulk-withdraw_approval').click();
  const dialog = page.getByTestId('patch-bulk-dialog');
  await expect(dialog.getByRole('heading', { name: 'Withdraw the approval of 2 selected updates?' })).toBeVisible();
  const counts = dialog.getByTestId('patch-bulk-counts');
  await expect(counts).toContainText('Approvals it withdraws: 2');
  await expect(counts).toContainText('Queued installations it stops: 1');
  await page.waitForTimeout(400); // the dialog fades in
  await page.screenshot({ path: `screenshots/patch-catalog-bulk-withdraw-${scheme}.png` });
  await dialog.getByTestId('patch-bulk-confirm').click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByText('Approvals withdrawn: 2')).toBeVisible();
  await expect(bar).toHaveCount(0); // the selection is cleared after the change
  await expect(page.getByTestId(`patch-row-${newest.kb_id}`)).toContainText('Not approved');
  const instances = (await (await request.get(`${API_URL}/api/v1/jobs/${job.id}`, { headers })).json()).instances;
  expect(instances.map((i: { status: string }) => i.status)).toEqual(['cancelled']);

  // select the loaded page, then everything that matches (105, not only the 100 loaded), untick one
  await page.getByTestId('patch-select-page').check();
  await expect(page.getByTestId('patch-bulk-count')).toHaveText('100 selected');
  await expect(page.getByTestId('patch-select-all-matching')).toContainText('All 100 loaded updates are selected.');
  await page.getByRole('button', { name: 'Select all 105 updates that match the filter' }).click();
  await expect(page.getByTestId('patch-bulk-count')).toHaveText('All 105 matching updates selected');
  await page.getByTestId(`patch-row-${newest.kb_id}`).getByRole('checkbox').uncheck();
  await expect(page.getByTestId('patch-bulk-count')).toHaveText('104 selected');
  await page.screenshot({ path: `screenshots/patch-catalog-bulk-selection-${scheme}.png` });

  await page.getByTestId('patch-bulk-approve').click();
  await expect(dialog.getByRole('heading', { name: 'Approve 104 selected updates?' })).toBeVisible();
  await expect(counts).toContainText('Updates it approves: 104');
  await page.waitForTimeout(400); // the dialog fades in
  await page.screenshot({ path: `screenshots/patch-catalog-bulk-approve-${scheme}.png` });
  await dialog.getByTestId('patch-bulk-confirm').click();
  await expect(page.getByText('Updates approved: 104')).toBeVisible();
  // one request with the filter and the unticked row, not 104 requests; the confirmed count went along
  const sent = bulkRequests.map((b) => JSON.parse(b)).filter((b) => b.action === 'approve' && !b.dry_run);
  expect(sent).toHaveLength(1);
  expect(sent[0].filter.search).toBe(tag);
  expect(sent[0].except_ids).toEqual([newest.id]);
  expect(sent[0].expected).toBe(104);
  const after = await catalog();
  expect(after.filter((e) => e.is_approved)).toHaveLength(104);
  expect(after.find((e) => e.id === newest.id)!.is_approved).toBe(false);

  // the rest of the list: "Load more" pages with limit + offset
  await page.getByRole('button', { name: 'Load more' }).click();
  await expect(page.getByTestId('patch-shown')).toHaveText('105 of 105 updates shown');
  await expect(page.getByRole('button', { name: 'Load more' })).toHaveCount(0);

  // a new search empties the selection (it belongs to the filter it was made in)
  await page.getByTestId(`patch-row-${second.kb_id}`).getByRole('checkbox').check();
  await expect(page.getByTestId('patch-bulk-count')).toHaveText('1 selected');
  await page.getByTestId('patches-search').fill(`${tag} update 1`);
  await expect(bar).toHaveCount(0);
});
}
