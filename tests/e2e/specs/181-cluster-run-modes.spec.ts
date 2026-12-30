import { test, expect } from '@playwright/test';
import { act, check, cluster, reply, take } from './cluster-run-agent';
import { answerPrompt, API_URL, login, runAlone } from './helpers';

// not while spec 146 has Settings -> Failover clusters Off (a run is refused then)
runAlone('failover-clusters');

/** No sideways scrolling at 1280 px */
async function fits(page: import('@playwright/test').Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
}

// "When?": in the maintenance window (the default), or now - with a reason, shown on the run and in the history
test('cluster run: now instead of in the maintenance window needs a reason and says so', async ({ page, request }) => {
  const { headers, clusterId, first, windows } = await cluster(request, `now-${Date.now()}`, { window: 'closed' });
  try {
    await page.setViewportSize({ width: 1280, height: 1000 });
    await login(page);
    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    await page.getByTestId('cluster-run-confirm').click();
    const panel = page.getByTestId('cluster-run-plan');
    const startButton = panel.getByTestId('cluster-run-start');
    const outline = panel.getByTestId('cluster-run-outline');
    await expect(panel.getByTestId('cluster-run-when-window')).toBeChecked();
    await expect(outline).toContainText("fits into the node's maintenance window");
    await expect(panel.getByTestId('cluster-run-refusals')).toContainText(`No maintenance window of ${first} is open now`);
    await expect(startButton).toBeDisabled();

    await panel.getByTestId('cluster-run-when-now').check();
    await expect(outline).toContainText("The first node's turn starts now.");
    await expect(panel.getByTestId('cluster-run-refusals')).toHaveCount(0);
    await expect(startButton).toBeDisabled();  // no reason yet
    await panel.getByTestId('cluster-run-when-reason').fill('The storage vendor waits (e2e)');
    await expect(startButton).toBeEnabled();
    await fits(page);
    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await page.waitForTimeout(600);  // the colours change with a transition
      await panel.screenshot({ path: `screenshots/cluster-run-now-plan-${scheme}.png` });
    }
    await startButton.click();
    await expect(page).toHaveURL(new RegExp(`/clusters/${clusterId}/runs/[0-9a-f-]{36}$`));
    await expect(page.getByTestId('cluster-run-now')).toContainText('does not wait for a maintenance window. Reason: The storage vendor waits (e2e)');
    // outside the window the first node is checked right away
    expect(await check(request, first)).toBe('drain');
    await expect(page.getByTestId('cluster-run-waiting')).toContainText(`Waiting for you: Drain on ${first}`, { timeout: 15_000 });
    await request.post(`${API_URL}/api/v1/cluster-runs/${page.url().split('/').pop()}/stop`, { headers, data: { reason: 'test end' } });
    await page.goto(`/clusters/${clusterId}/runs`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('cluster-runs-table')).toContainText('now, outside the window');
  } finally {
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});

// The kill switch: the running step ends, then the run waits - who, when, why and the emptied node are on its page, the
// history says so - and only "Let the run go on" moves it, once the switch is off
test('cluster run: the kill switch holds a run until someone lets it go on', async ({ page, request }) => {
  const { headers, clusterId, first, windows } = await cluster(request, `hold-${Date.now()}`);
  try {
    await page.setViewportSize({ width: 1280, height: 1000 });
    await login(page);
    const started = await request.post(`${API_URL}/api/v1/clusters/${clusterId}/runs`, { headers, data: { mode: 'confirm' } });
    const runId = (await started.json()).id as string;
    expect(await check(request, first)).toBe('drain');
    await request.post(`${API_URL}/api/v1/cluster-runs/${runId}/confirm`, { headers, data: { step: 'drain', position: 1 } });
    await act(request, first);
    expect(await check(request, first, 'skip')).toBe('maintenance_on');

    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    const line = page.getByTestId('cluster-run-kill-cluster');
    await expect(line).toContainText('finishes its running step, then waits');
    await line.getByTestId('cluster-run-kill-cluster-on').click();
    await answerPrompt(page, 'cluster-run-kill-cluster-prompt', 'storage alarm (e2e)', 'Turn on the kill switch of this cluster?');
    await expect(page.getByText(`1 run waits before its next step. Emptied now: ${first}.`)).toBeVisible();
    await expect(page.getByTestId('cluster-runs-table')).toContainText('held by the kill switch');

    await page.goto(`/clusters/${clusterId}/runs/${runId}`, { waitUntil: 'domcontentloaded' });
    const held = page.getByTestId('cluster-run-held');
    await expect(held).toContainText(`waits before Install updates on ${first}`);
    await expect(held.getByTestId('cluster-run-held-by')).toContainText('Reason: storage alarm (e2e)');
    await expect(held.getByTestId('cluster-run-held-emptied')).toContainText(`${first} is emptied`);
    await expect(held.getByTestId('cluster-run-held-switch-on')).toContainText('Switch it off first');
    await expect(page.getByTestId('cluster-run-continue')).toHaveCount(0);
    await fits(page);

    await held.getByTestId('cluster-run-held-switch-on').getByRole('link').click();
    await line.getByTestId('cluster-run-kill-cluster-off').click();
    await expect(page.getByText('Held runs still wait')).toBeVisible();
    await page.goto(`/clusters/${clusterId}/runs/${runId}`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('cluster-run-continue')).toBeVisible();
    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await page.waitForTimeout(600);  // the colours change with a transition
      await page.screenshot({ path: `screenshots/cluster-run-held-${scheme}.png` });
    }
    await page.getByTestId('cluster-run-continue').click();
    await expect(held).toHaveCount(0);
    expect(await check(request, first)).toBe('install');  // checked again
    await expect(page.getByTestId('cluster-run-waiting')).toContainText(`Install updates on ${first}`, { timeout: 15_000 });
    await request.post(`${API_URL}/api/v1/cluster-runs/${runId}/stop`, { headers, data: { reason: 'test end' } });
  } finally {
    await request.put(`${API_URL}/api/v1/clusters/${clusterId}/kill-switch`, { headers, data: { on: false } });
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});

// Staged: every node installs first, then the run waits for the OK to restart. A problem found after the OK is shown and
// nothing restarts; with it put right, the OK starts the restarts
test('cluster run: staged installs first and restarts only with an OK', async ({ page, request }) => {
  const rollup = 'Package_for_RollupFix~x~amd64~~20348.2966.1.1';
  const asks = { autoInstall: false, autoUpdate: 'AUOptions 7: downloads by itself, notifies before install and before restart' };
  const { headers, clusterId, first, windows } = await cluster(request, `stg-${Date.now()}`,
    { local: { ...asks, restartPending: false, restartReasons: [], pendingRollups: [] } });
  const second = first.replace('e2e-cfb-', 'e2e-cfa-');
  try {
    await page.setViewportSize({ width: 1280, height: 1000 });
    await login(page);
    // one update waits for the first node
    const kb = `KB59${String(Date.now()).slice(-5)}`;
    const nodeId = (await (await request.get(`${API_URL}/api/v1/nodes/${first}`, { headers })).json()).id as string;
    expect((await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers, data: { node_id: first, scan: { status: 'succeeded', source: 'wsus' },
      patches: [{ kb_id: kb, title: `2026-12 Cumulative Update (${kb})`, category: 'security', severity: 'Critical', update_id: crypto.randomUUID() }] } })).ok()).toBeTruthy();
    const entry = (await (await request.get(`${API_URL}/api/v1/patches/catalog?search=${kb}`, { headers })).json()).items[0];
    expect((await request.patch(`${API_URL}/api/v1/patches/catalog/${entry.id}/approve`, { headers })).ok()).toBeTruthy();
    expect((await request.post(`${API_URL}/api/v1/jobs`, { headers, data: { name: 'e2e updates', targetType: 'device', targetId: nodeId,
      commandType: 'patch_install', commandData: { kb_ids: [kb], timeout: 1800 } } })).ok()).toBeTruthy();

    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    await page.getByTestId('cluster-run-confirm').click();
    const panel = page.getByTestId('cluster-run-plan');
    await panel.getByTestId('cluster-run-staged').check();
    await expect(panel.getByTestId('cluster-run-outline')).toContainText('The run waits for your OK to restart.');
    await expect(panel.getByTestId('cluster-run-staged-risks')).toContainText('two nodes without a witness');
    await expect(panel.getByTestId('cluster-run-refusals')).toHaveCount(0);
    await fits(page);
    const shots = async (target: import('@playwright/test').Locator | import('@playwright/test').Page, name: string) => {
      for (const scheme of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme: scheme });
        await page.waitForTimeout(600);  // the colours change with a transition
        await target.screenshot({ path: `screenshots/${name}-${scheme}.png` });
      }
    };
    await shots(panel, 'cluster-run-staged-plan');
    await panel.getByTestId('cluster-run-start').click();
    await expect(page).toHaveURL(new RegExp(`/clusters/${clusterId}/runs/[0-9a-f-]{36}$`));

    const waiting = page.getByTestId('cluster-run-waiting');
    await expect(waiting).toContainText(`Install first (staged) on ${first}`, { timeout: 15_000 });
    await waiting.getByTestId('cluster-run-confirm-step').click();
    await reply(request, await take(request, first, 'patch_install'), { installed: [kb], failed: [], outcomes: { [kb]: { outcome: 'installed' } } });
    const pending = { bootedAt: '2026-01-01T00:00:00Z', restartPending: true, pendingRollups: [rollup] };
    await act(request, first, 'done', pending);
    await expect(waiting).toContainText(`Install first (staged) on ${second}`, { timeout: 15_000 });
    await waiting.getByTestId('cluster-run-confirm-step').click();
    await act(request, second, 'done', { bootedAt: '2026-01-01T00:00:00Z', restartPending: false, pendingRollups: [] });

    const wait = page.getByTestId('cluster-run-restart-wait');
    await expect(wait).toContainText(`These nodes still need their restart: ${first}.`, { timeout: 15_000 });
    await expect(page.getByRole('heading', { level: 1 })).toContainText('installed, waiting for the OK to restart');
    await fits(page);
    await shots(page, 'cluster-run-staged-wait');

    // Windows Update got another setting meanwhile: named, nothing restarts
    const ready = { ...asks, restartPending: true, pendingRollups: [rollup] };
    const nothing = { ...asks, restartPending: false, pendingRollups: [] };
    await wait.getByTestId('cluster-run-restart-ok').click();
    await expect(wait.getByTestId('cluster-run-restart-checking')).toContainText(`${first} is being checked`, { timeout: 15_000 });
    await check(request, first, 'would_do', { ...ready, autoInstall: true, autoUpdate: 'AUOptions 4: installs at the scheduled time' });
    await check(request, second, 'would_do', nothing);
    await expect(wait.getByTestId('cluster-run-restart-problems')).toContainText(`${first}: Windows Update may restart it by itself`, { timeout: 15_000 });
    await shots(page, 'cluster-run-staged-problem');

    await wait.getByTestId('cluster-run-restart-ok').click();
    await check(request, first, 'would_do', ready);
    await check(request, second, 'would_do', nothing);
    expect(await check(request, first, 'would_do', ready)).toBe('drain');
    await expect(waiting).toContainText(`Waiting for you: Drain on ${first}`, { timeout: 15_000 });
    await expect(wait).toHaveCount(0);
    await request.post(`${API_URL}/api/v1/cluster-runs/${page.url().split('/').pop()}/stop`, { headers, data: { reason: 'test end' } });
    await page.goto(`/clusters/${clusterId}/runs`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('cluster-runs-table')).toContainText('staged');
  } finally {
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});

// Automatic runs have the same choice; "now" is not offered for runs that start by themselves, and the page says why. A run
// that was due and did not start is named with its reason
test('cluster run: automatic runs can install first and wait for an OK', async ({ page, request }) => {
  const { headers, clusterId, first, windows } = await cluster(request, `auto-${Date.now()}`);
  try {
    await page.setViewportSize({ width: 1280, height: 1000 });
    await login(page);
    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    await page.getByTestId('cluster-run-auto-summary').click();
    const staged = page.getByTestId('cluster-run-auto-staged');
    await expect(staged).not.toBeChecked();
    await expect(page.getByTestId('cluster-run-auto-when')).toContainText('always restart nodes in the maintenance window');
    await staged.click();
    await expect(page.getByText('Automatic runs now install first and wait for your OK')).toBeVisible();
    await expect(staged).toBeChecked();
    const saved = await (await request.get(`${API_URL}/api/v1/clusters/${clusterId}/run-settings`, { headers })).json();
    expect([saved.auto.on, saved.auto.staged]).toEqual([false, true]);

    await page.route(`**/clusters/${clusterId}/run-settings`, (route) => route.fulfill({ json: { ...saved, auto: { ...saved.auto, on: true, by: 'admin',
      at: new Date().toISOString(), blocked: { at: new Date().toISOString(),
        refusals: [{ code: 'staged_auto_install', node: first, value: 'AUOptions 4', message: 'in English' }] } } } }));
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('cluster-run-auto-state')).toContainText('staged');
    await expect(page.getByTestId('cluster-run-auto-state')).toContainText('updates wait, no run started');
    await page.getByTestId('cluster-run-auto-summary').click();
    await expect(page.getByTestId('cluster-run-auto-blocked')).toContainText(`${first}: Windows may install or restart by itself (AUOptions 4)`);
    await fits(page);
    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await page.waitForTimeout(600);  // the colours change with a transition
      await page.getByTestId('cluster-run-auto-block').screenshot({ path: `screenshots/cluster-run-auto-staged-${scheme}.png` });
    }
    // the start dialog of an automatic run begins with the cluster's choice
    await page.getByTestId('cluster-run-auto').click();
    const panel = page.getByTestId('cluster-run-plan');
    await expect(panel.getByTestId('cluster-run-staged')).toBeChecked();
    await expect(panel.getByTestId('cluster-run-outline')).toContainText('There are no clicks, only your OK to restart.');
  } finally {
    await page.unrouteAll({ behavior: 'ignoreErrors' });
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});
