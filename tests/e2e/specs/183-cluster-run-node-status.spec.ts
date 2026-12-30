import { test, expect, type APIRequestContext, type Page } from '@playwright/test';
import { act, check, cluster, reply, take } from './cluster-run-agent';
import { API_URL, login, runAlone } from './helpers';

// not while spec 146 has Settings -> Failover clusters Off (a run is refused then)
runAlone('failover-clusters');

const AU7 = { autoInstall: false, pendingRollups: [], restartPending: false, autoUpdate: 'AUOptions 7: notify' };
const ROLLUP = 'Package_for_RollupFix~x~amd64~~20348.2966.1.1';

/** No sideways scrolling at 1280 px, the page and its tables */
async function fits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  for (const id of ['cluster-nodes', 'cluster-run-plan-order'])
    for (const table of await page.getByTestId(id).locator('table').all())
      expect(await table.evaluate((el) => el.scrollWidth <= el.parentElement!.clientWidth), id).toBe(true);
}

const row = (page: Page, node: string) => page.getByTestId('cluster-run-plan-order').getByRole('row').filter({ hasText: node }).getByTestId('node-run-status');
const cell = (page: Page, node: string) => page.getByTestId('cluster-node-row').filter({ hasText: node }).getByTestId('node-run-status');

/** An approved cumulative update that waits for the node */
async function update(request: APIRequestContext, headers: Record<string, string>, hostname: string) {
  const kb = `KB59${Math.floor(10000 + Math.random() * 89999)}`;
  expect((await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers, data: { node_id: hostname, scan: { status: 'succeeded', source: 'wsus' },
    patches: [{ kb_id: kb, title: `2026-12 Cumulative Update (${kb})`, category: 'security', severity: 'Critical', update_id: crypto.randomUUID() }] } })).ok()).toBeTruthy();
  const found = (await (await request.get(`${API_URL}/api/v1/patches/catalog?search=${kb}`, { headers })).json()).items as { id: string; kb_id: string }[];
  expect((await request.patch(`${API_URL}/api/v1/patches/catalog/${found.find((p) => p.kb_id === kb)!.id}/approve`, { headers })).ok()).toBeTruthy();
  const id = (await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json()).id;
  expect((await request.post(`${API_URL}/api/v1/jobs`, { headers, data: { name: 'e2e updates', targetType: 'device', targetId: id,
    commandType: 'patch_install', commandData: { kb_ids: [kb], timeout: 1800 } } })).ok()).toBeTruthy();
  return kb;
}

// A staged run as its admin sees it: installed is not done, both pages say the same and follow by themselves
test('cluster run: which node is installed, which one waits, on both pages', async ({ page, context, request }) => {
  test.setTimeout(120_000);
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  const { headers, clusterId, first, windows } = await cluster(request, `nst-${Date.now()}`, { local: AU7 });
  const second = first.replace('e2e-cfb-', 'e2e-cfa-');
  const kb = await update(request, headers, first);
  const post = (path: string, data: object = {}) => request.post(`${API_URL}/api/v1/${path}`, { headers, data });
  let runId = '';
  try {
    const started = await post(`clusters/${clusterId}/runs`, { mode: 'confirm', staged: true });
    expect(started.ok(), await started.text()).toBeTruthy();
    runId = (await started.json()).id;
    await page.setViewportSize({ width: 1280, height: 1000 });
    await login(page);
    await page.goto(`/clusters/${clusterId}/runs/${runId}`, { waitUntil: 'domcontentloaded' });
    const progress = page.getByTestId('cluster-run-progress');
    await expect(progress).toHaveText('0 of 2 nodes installed');
    await expect(row(page, first)).toContainText('Waiting for you: Install first (staged)');
    await expect(row(page, second)).toHaveText('Waiting for its turn');

    // the page is not loaded again from here: it follows by itself
    expect((await post(`cluster-runs/${runId}/confirm`, { step: 'stage_install', position: 1 })).ok()).toBeTruthy();
    await expect(row(page, first)).toContainText('Installs updates', { timeout: 15_000 });
    await expect(row(page, first)).toContainText('since ');
    await reply(request, await take(request, first, 'patch_install'), { installed: [kb], failed: [], outcomes: { [kb]: { outcome: 'installed' } } });
    await act(request, first, 'done', { restartPending: true, pendingRollups: [ROLLUP], bootedAt: '2026-01-01T00:00:00Z' });
    await expect(row(page, first)).toContainText('Updates installed, restart pending', { timeout: 15_000 });
    await expect(row(page, first)).toContainText('1 update');
    await expect(row(page, first)).not.toContainText('Done');
    await expect(row(page, second)).toContainText('Waiting for you: Install first (staged)');
    await expect(progress).toHaveText('1 of 2 nodes installed');
    await fits(page);
    await page.getByTestId('cluster-run-copy').click();
    await expect(page.getByText('The run is in the clipboard')).toBeVisible();
    const copied = await page.evaluate(() => navigator.clipboard.readText());
    expect(copied).toContain('Status of the nodes: 1 of 2 nodes installed');
    expect(copied).toContain(`  1. ${first}: Updates installed, restart pending (1 update, ended `);
    const words = await row(page, first).innerText();

    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('cluster-nodes-progress')).toHaveText('Cluster run: 1 of 2 nodes installed');
    await expect(cell(page, first)).toBeVisible();
    expect(await cell(page, first).innerText()).toBe(words);
    await expect(cell(page, second)).toContainText('Waiting for you: Install first (staged)');
    await fits(page);

    // stopped: the last run stays visible, and its details open at the node
    await post(`cluster-runs/${runId}/stop`, { reason: 'test end' });
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('cluster-nodes-progress')).toContainText('Last cluster run (');
    await expect(cell(page, first)).toContainText('Updates installed, not restarted by this run');
    await expect(cell(page, second)).toContainText('Stopped: Install first (staged)');
    await expect(cell(page, second)).toContainText(`stopped by admin before Install first (staged) of ${second}: test end`);
    await cell(page, second).getByTestId('node-run-details').click();
    await expect(page).toHaveURL(new RegExp(`/runs/${runId}#node-2$`));
    await expect(page.getByTestId('cluster-run-stopped')).toBeInViewport();
  } finally {
    if (runId) await post(`cluster-runs/${runId}/stop`, { reason: 'test end' });
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});

// Every status has its words and an icon, never a colour alone - in English and German
test('cluster run: every status of a node in words with an icon', async ({ page, request }) => {
  const { headers, clusterId, first, windows } = await cluster(request, `nsw-${Date.now()}`);
  const time = '2026-12-24T09:10:00Z';
  const done = { updates: ['KB5050001', 'KB5050002'], restarted: true, endedAt: time, seconds: 3900 };
  const statuses: [object, string, string][] = [
    [{ code: 'waiting' }, 'Waiting for its turn', 'Wartet, bis er an der Reihe ist'],
    [{ code: 'working', step: 'drain', phase: 'execute', since: time }, 'Moves its roles to the other nodes', 'Verschiebt seine Rollen auf die anderen Knoten'],
    [{ code: 'working', step: 'resume', phase: 'preview', since: time }, 'Checks before the next step', 'Prüfungen vor dem nächsten Schritt'],
    [{ code: 'working', step: 'resume', phase: 'storage_wait', since: time }, 'Waits for Windows to finish work on the storage', 'Wartet, bis Windows'],
    [{ code: 'waiting_for_you', step: 'restart', since: time }, 'Waiting for you: Restart', 'Wartet auf Sie: Neustart'],
    [{ code: 'on_hold', step: 'restart', held: true, since: time }, 'On hold: Restart', 'Festgehalten: Neustart'],
    [{ code: 'window', step: 'drain', since: time }, 'Waiting for a maintenance window: Drain', 'Wartet auf ein Wartungsfenster'],
    [{ code: 'staged', ...done }, 'Updates installed, restart pending', 'Updates installiert, Neustart steht aus'],
    [{ code: 'done', ...done, build: '20348.2966' }, 'Done2 updates · new Windows build 20348.2966 · ended', 'Fertig2 Updates · neuer Windows-Build 20348.2966'],
    [{ code: 'nothing_to_do', endedAt: time }, 'Nothing to do', 'Nichts zu tun'],
    [{ code: 'failed', step: 'install', reason: 'failed: 0x80240022', endedAt: time, wentOn: true }, 'the run went on', 'der Lauf ging weiter'],
    [{ code: 'stopped', step: 'drain', reason: 'stopped by admin', endedAt: time }, 'Stopped: Drain', 'Angehalten: Ausgleichen (Drain)'],
    [{ code: 'skipped', step: 'install', reason: 'failed: 0x80240022' }, 'Skipped: not restarted', 'Übersprungen: nicht neu gestartet'],
    [{ code: 'not_reached' }, 'Not reached', 'Nicht erreicht'],
  ];
  let runId = '';
  try {
    runId = (await (await request.post(`${API_URL}/api/v1/clusters/${clusterId}/runs`, { headers, data: { mode: 'confirm' } })).json()).id;
    expect(await check(request, first)).toBe('drain');
    await page.route(`**/cluster-runs/${runId}`, async (route) => {
      const run = await (await route.fetch()).json();
      const node = run.nodes[0];
      run.nodes = statuses.map(([status], i) => ({ ...node, position: i + 1, name: `NODE${String(i + 1).padStart(2, '0')}`, results: [], status }));
      run.progress = { part: 'restart', count: 14, done: 1, nothing: 1, failed: 2 };
      await route.fulfill({ json: run });
    });
    await page.setViewportSize({ width: 1280, height: 1000 });
    await login(page);
    for (const [locale, column, progress] of [['en', 1, '1 of 14 nodes restarted, 1 with nothing to do, 2 failed'],
                                              ['de', 2, '1 von 14 Knoten neu gestartet, 1 ohne Arbeit, 2 fehlgeschlagen']] as const) {
      await page.evaluate((l) => localStorage.setItem('locale', l), locale);
      await page.goto(`/clusters/${clusterId}/runs/${runId}`, { waitUntil: 'domcontentloaded' });
      await expect(page.getByTestId('cluster-run-progress')).toHaveText(progress);
      const cells = page.getByTestId('cluster-run-plan-order').getByTestId('node-run-status');
      await expect(cells).toHaveCount(statuses.length);
      for (const [i, status] of statuses.entries()) {
        await expect(cells.nth(i)).toContainText(status[column]);
        await expect(cells.nth(i).locator('svg')).toHaveCount(1);
      }
      await expect(cells.nth(8)).toContainText('1 h 5 min');
      await fits(page);
    }
  } finally {
    await page.unrouteAll({ behavior: 'ignoreErrors' });
    if (runId) await request.post(`${API_URL}/api/v1/cluster-runs/${runId}/stop`, { headers, data: { reason: 'test end' } });
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});
