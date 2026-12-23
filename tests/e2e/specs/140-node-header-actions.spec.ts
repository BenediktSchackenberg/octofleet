import { test, expect, type APIRequestContext, type Page } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The node page header: one action bar top right in a fixed order (Remote, Collect inventory, Reboot, Cancel reboot's
// place, "..."), the same positions on every node - an ordinary node, a cluster node with its cluster and waiting
// lines, a node with a planned reboot (Cancel reboot) and a node with a long subtitle ("update available"). The
// lines are status lines under the groups, not in the bar. Light and dark; narrow screens stack the bar under the name.

type Box = { x: number; y: number; width: number; height: number };

async function push(request: APIRequestContext, hostname: string, system: object) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: { hostname, nodeId: hostname, system } })).ok()).toBeTruthy();
  return { headers, node: await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json() };
}

const WINDOWS = { os: { name: 'Microsoft Windows Server 2025 Datacenter', agentVersion: '0.9.9' } };

async function open(page: Page, nodeId: string) {
  await page.goto(`/nodes/${nodeId}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('button', { name: 'Collect inventory' })).toBeEnabled();
  // the reboot state (GET /nodes/{id}/reboot) has arrived: Reboot or Cancel reboot's place is drawn
  await expect(page.getByTestId('node-actions').getByRole('button', { name: 'Reboot', exact: true })).toBeVisible();
}

/** The action buttons' boxes: Remote, Collect inventory, Reboot, Cancel reboot (or its kept place), "..." */
async function boxes(page: Page): Promise<Record<string, Box>> {
  const bar = page.getByTestId('node-actions');
  const cancel = bar.getByRole('button', { name: 'Cancel reboot' });
  const out: Record<string, Box> = {
    remote: (await bar.getByRole('button', { name: 'Remote' }).boundingBox())!,
    collect: (await bar.getByRole('button', { name: 'Collect inventory' }).boundingBox())!,
    reboot: (await bar.getByRole('button', { name: 'Reboot', exact: true }).boundingBox())!,
    cancel: (await ((await cancel.count()) ? cancel : page.getByTestId('cancel-reboot-slot')).boundingBox())!,
    more: (await bar.getByRole('button', { name: 'More actions' }).boundingBox())!,
  };
  return out;
}

function same(a: Record<string, Box>, b: Record<string, Box>, what: string) {
  for (const key of Object.keys(a)) {
    for (const k of ['x', 'y', 'width', 'height'] as const) {
      expect(Math.abs(a[key][k] - b[key][k]), `${what}: ${key}.${k} ${a[key][k]} vs ${b[key][k]}`).toBeLessThanOrEqual(1);
    }
  }
}

for (const scheme of ['light', 'dark'] as const) {
test(`node header: the action buttons stay in place on every node (${scheme})`, async ({ page, request }) => {
  const stamp = `${scheme}-${Date.now()}`;
  // the same name length on every node: the comparison is about the header, not the name
  const plain = await push(request, `e2e-hdr-plain-${stamp}`, WINDOWS);
  const clustered = await push(request, `e2e-hdr-clust-${stamp}`, { ...WINDOWS,
    cluster: { member: true, state: 'member', name: `CLU-HDR-${String(Date.now()).slice(-6)}`, nodes: ['NODE-A', 'NODE-B'], s2d: true, error: null } });
  // an install that waits for a maintenance window: the waiting line
  expect((await request.post(`${API_URL}/api/v1/jobs`, { headers: clustered.headers, data: {
    name: `Install for ${clustered.node.hostname}`, targetType: 'device', targetId: clustered.node.id, commandType: 'install_package',
    commandData: { packageId: crypto.randomUUID(), versionId: crypto.randomUUID() } } })).ok()).toBeTruthy();
  await request.get(`${API_URL}/api/v1/jobs/pending/${clustered.node.hostname}`, { headers: clustered.headers });
  const planned = await push(request, `e2e-hdr-cancl-${stamp}`, WINDOWS);
  expect((await request.post(`${API_URL}/api/v1/nodes/reboot`, { headers: planned.headers,
    data: { node_ids: [planned.node.id], when: 'in', minutes: 120 } })).ok()).toBeTruthy();
  // a Linux agent behind the server's: "agent 0.0.1-linux - update available (<latest>)", with a long OS name
  const outdated = await push(request, `e2e-hdr-outdt-${stamp}`,
    { os: { name: 'Debian GNU/Linux 13 (trixie) with a rather long distribution description', agentVersion: '0.0.1-linux' } });

  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));

  await open(page, plain.node.id);
  await expect(page.getByTestId('node-header-notes')).toBeHidden();   // nothing to say: no empty space
  const reference = await boxes(page);
  // the fixed order, left to right, in one row
  const order = ['remote', 'collect', 'reboot', 'cancel', 'more'];
  for (let i = 1; i < order.length; i++) {
    expect(reference[order[i]].x).toBeGreaterThan(reference[order[i - 1]].x + reference[order[i - 1]].width - 1);
    expect(Math.abs(reference[order[i]].y - reference.remote.y)).toBeLessThanOrEqual(1);
  }
  // Cancel reboot's place is kept but neither visible nor reachable
  await expect(page.getByRole('button', { name: 'Cancel reboot' })).toHaveCount(0);
  await page.getByTestId('node-header').screenshot({ path: `screenshots/node-header-plain-${scheme}.png` });

  await open(page, clustered.node.id);
  const reboot = page.getByRole('button', { name: 'Reboot', exact: true });
  await expect(reboot).toBeDisabled();
  await expect(page.getByTestId('reboot-disabled-cluster')).toHaveAttribute('title', /does not restart failover cluster nodes/);
  const notes = page.getByTestId('node-header-notes');
  await expect(notes.getByTestId('cluster-node')).toHaveClass(/text-amber-700/);
  await expect(notes.getByTestId('cluster-install-window')).toContainText('(1 waiting)');
  await expect(page.getByTestId('node-actions').getByTestId('cluster-node')).toHaveCount(0);
  // the lines are under the name block, below the action bar's top
  expect((await notes.boundingBox())!.y).toBeGreaterThan(reference.remote.y + reference.remote.height);
  same(reference, await boxes(page), 'cluster node');
  await page.getByTestId('node-header').screenshot({ path: `screenshots/node-header-cluster-${scheme}.png` });

  await open(page, planned.node.id);
  const cancel = page.getByTestId('node-actions').getByRole('button', { name: 'Cancel reboot' });
  await expect(cancel).toBeVisible();
  await expect(page.getByTestId('node-header-notes').getByTestId('reboot-planned')).toContainText('Reboot requested');
  same(reference, await boxes(page), 'planned reboot');
  await page.getByTestId('node-header').screenshot({ path: `screenshots/node-header-cancel-${scheme}.png` });

  await open(page, outdated.node.id);
  await expect(page.getByTestId('agent-outdated')).toContainText('update available');
  same(reference, await boxes(page), 'long subtitle');
  await page.getByTestId('node-header').screenshot({ path: `screenshots/node-header-outdated-${scheme}.png` });
});
}

test('node header: narrow screens stack the action bar under the name block', async ({ page, request }) => {
  const stamp = Date.now();
  const clustered = await push(request, `e2e-hdr-narrow-${stamp}`, { ...WINDOWS,
    cluster: { member: true, state: 'member', name: `CLU-NRW-${String(stamp).slice(-6)}`, nodes: ['NODE-A', 'NODE-B'], s2d: false, error: null } });
  await page.setViewportSize({ width: 600, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await open(page, clustered.node.id);
  const notes = (await page.getByTestId('node-header-notes').boundingBox())!;
  const bar = (await page.getByTestId('node-actions').boundingBox())!;
  expect(bar.y).toBeGreaterThanOrEqual(notes.y + notes.height - 1);
  // one row: no kept place for Cancel reboot here, so "..." does not drop to a row of its own
  const actions = page.getByTestId('node-actions');
  const remote = (await actions.getByRole('button', { name: 'Remote' }).boundingBox())!;
  const more = (await actions.getByRole('button', { name: 'More actions' }).boundingBox())!;
  expect(Math.abs(more.y - remote.y)).toBeLessThanOrEqual(1);
  // the clock stays beside the waiting line's wrapping text, not on a row of its own
  const waiting = page.getByTestId('cluster-install-window');
  const icon = (await waiting.locator('svg').first().boundingBox())!;
  const text = (await waiting.locator(':scope > span').first().boundingBox())!;
  expect(text.x).toBeGreaterThanOrEqual(icon.x + icon.width - 1);
  expect(Math.abs(text.y - icon.y)).toBeLessThanOrEqual(4);
  await page.getByTestId('node-header').screenshot({ path: 'screenshots/node-header-narrow.png' });
});

// C9-12 (lab 2026-12-20): the facts line under the name wrapped inside a part ("Agent" on one line, "0.9.9" on the
// next); it breaks only between whole parts - each part is one line box, even on a phone
test('node header: the facts line breaks between whole parts, never inside one', async ({ page, request }) => {
  const stamp = Date.now();
  const { node } = await push(request, `e2e-hdr-facts-${stamp}`, WINDOWS);
  await page.setViewportSize({ width: 360, height: 900 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await open(page, node.id);
  const parts = page.getByTestId('node-facts').getByTestId('node-fact');
  await expect(parts.first()).toBeVisible();
  // narrower than the longest part ("Last seen <date>, <time>"), so a part with spaces would wrap inside itself
  await page.getByTestId('node-facts').evaluate((e) => { (e as HTMLElement).style.maxWidth = '140px'; });
  const lines = await parts.evaluateAll((els) => els.map((e) => [e.textContent, e.getClientRects().length]));
  expect(lines.length).toBeGreaterThanOrEqual(3);
  for (const [text, rects] of lines) expect(rects, `"${text}" is one line`).toBe(1);
  // and the line did wrap somewhere: the parts are not all on one row at 360 px
  const tops = await parts.evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().top)));
  expect(new Set(tops).size).toBeGreaterThan(1);
});
