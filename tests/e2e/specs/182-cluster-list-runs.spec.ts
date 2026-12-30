import { test, expect } from '@playwright/test';
import { act, check, cluster, reply, take } from './cluster-run-agent';
import { API_URL, login, runAlone } from './helpers';

// not while spec 146 has Settings -> Failover clusters Off (a run is refused then)
runAlone('failover-clusters');

// Fleet -> Clusters says which cluster works, which waits for a person, which is on hold and where the last run went wrong;
// the active ones stand on top, each entry leads to its run, and an open list follows by itself
test('cluster list: the cluster run of every cluster', async ({ page, request }) => {
  test.setTimeout(120_000);
  const tag = `list${Date.now()}`;
  const made: Record<string, Awaited<ReturnType<typeof cluster>>> = {};
  const runs: Record<string, string> = {};
  // names in this order: without the runs on top the idle cluster would be first
  for (const key of ['a-idle', 'b-failed', 'c-held', 'd-click', 'e-works']) made[key] = await cluster(request, `${tag}-${key}`);
  const { headers } = made['a-idle'];
  const post = (path: string, data: object) => request.post(`${API_URL}/api/v1/${path}`, { headers, data });
  try {
    for (const key of ['b-failed', 'c-held', 'd-click', 'e-works']) {
      const started = await post(`clusters/${made[key].clusterId}/runs`, { mode: 'confirm' });
      expect(started.ok(), await started.text()).toBeTruthy();
      runs[key] = (await started.json()).id;
      expect(await check(request, made[key].first)).toBe('drain');
      if (key === 'b-failed' || key === 'e-works') expect((await post(`cluster-runs/${runs[key]}/confirm`, { step: 'drain', position: 1 })).ok()).toBeTruthy();
    }
    await act(request, made['b-failed'].first, 'failed');
    await request.put(`${API_URL}/api/v1/clusters/${made['c-held'].clusterId}/kill-switch`, { headers, data: { on: true, reason: 'e2e' } });

    await page.setViewportSize({ width: 1280, height: 1000 });
    await login(page);
    await page.goto(`/clusters?q=${tag}`, { waitUntil: 'domcontentloaded' });
    const rows = page.getByTestId('clusters-table').getByRole('row');
    const row = (key: string) => rows.filter({ hasText: made[key].name });
    await expect(rows).toHaveCount(6);
    await expect(page.getByTestId('clusters-table').locator('tbody tr td:first-child a')).toHaveText(
      ['c-held', 'd-click', 'e-works', 'a-idle', 'b-failed'].map((key) => made[key].name));
    await expect(row('d-click')).toContainText('Waiting for you');
    await expect(row('d-click')).toContainText(`${made['d-click'].first} (1 of 2): waiting for the confirmation of Drain.`);
    await expect(row('d-click')).toContainText('since ');
    await expect(row('e-works').getByTestId('cluster-list-run').getByRole('link')).toHaveText(`${made['e-works'].first} (1 of 2): Drain runs.`);
    await expect(row('c-held')).toContainText('On hold');
    await expect(row('c-held')).toContainText('Kill switch of this cluster');
    await expect(row('b-failed')).toContainText('Last run failed');
    await expect(row('a-idle').getByTestId('cluster-list-run')).toHaveCount(0);
    await expect(page.getByTestId('cluster-read-only')).toContainText('Open a cluster to start a run');
    await expect(page.getByTestId('cluster-read-only')).not.toContainText('below');
    // nothing scrolls sideways, the page and the table
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
    expect(await page.getByTestId('clusters-table').evaluate((el) => el.scrollWidth <= el.parentElement!.clientWidth)).toBe(true);
    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await page.waitForTimeout(600);  // the colours change with a transition
      await page.screenshot({ path: `screenshots/clusters-list-runs-${scheme}.png` });
    }

    // the step ends meanwhile: the open list follows when the window gets the focus back
    await act(request, made['e-works'].first);
    await expect(async () => {
      await page.evaluate(() => window.dispatchEvent(new Event('focus')));
      await expect(row('e-works')).toContainText('checking before Start storage maintenance', { timeout: 1_500 });
    }).toPass({ timeout: 15_000 });

    for (const key of ['b-failed', 'c-held', 'd-click', 'e-works'])
      await expect(row(key).getByTestId('cluster-list-run').getByRole('link')).toHaveAttribute('href', `/clusters/${made[key].clusterId}/runs/${runs[key]}`);
    await row('d-click').getByTestId('cluster-list-run').getByRole('link').click();
    await expect(page).toHaveURL(new RegExp(`/runs/${runs['d-click']}$`));
    await expect(page.getByTestId('cluster-run-waiting')).toContainText('Waiting for you: Drain');
  } finally {
    await request.put(`${API_URL}/api/v1/clusters/${made['c-held'].clusterId}/kill-switch`, { headers, data: { on: false } });
    for (const id of Object.values(runs)) await post(`cluster-runs/${id}/stop`, { reason: 'test end' });
    for (const c of Object.values(made)) for (const w of c.windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});

// A staged pretend run: the steps of each node in the order of a staged run, the same as the plan above them
test('cluster run: a staged pretend run shows the installation first on each node', async ({ page, request }) => {
  const { headers, clusterId, first, windows } = await cluster(request, `stgp-${Date.now()}`);
  try {
    await login(page);
    const runId = (await (await request.post(`${API_URL}/api/v1/clusters/${clusterId}/runs`, { headers, data: { mode: 'pretend', staged: true } })).json()).id;
    for (const host of [first, first.replace('e2e-cfb-', 'e2e-cfa-')]) {
      const job = await take(request, host, 'cluster_pretend');
      await reply(request, job, { kind: 'cluster_run_report', version: 2, runId, mode: 'pretend', node: host, readAt: new Date().toISOString(),
        stopStep: null, stopReason: null, readMs: 300, planMs: 1, cpuMs: 9, agentVersion: '0.12.2.0', log: [], error: null,
        steps: ['precheck', 'drain', 'maintenance_on', 'install', 'restart'].map((step) => ({ step, action: `would ${step} ${host}`, command: null,
          decision: 'would_do', reason: 'fixture', details: null, checks: [] })) });
    }
    await page.goto(`/clusters/${clusterId}/runs/${runId}`, { waitUntil: 'domcontentloaded' });
    for (const position of [1, 2])
      await expect(page.getByTestId(`cluster-run-node-${position}`).locator('tr[data-testid^="cluster-run-step-"] > td:first-child')).toHaveText(
        ['Checks', 'Install first (staged)', 'Drain', 'Start storage maintenance', 'Restart']);
  } finally {
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});

// The plan names every part of a turn's time: with "up to 54 min" the parts add up to 54
test('cluster run: the time of the last turn names the roles that move after it, and the scripts', async ({ page, request }) => {
  const { headers, clusterId, windows } = await cluster(request, `turn-${Date.now()}`);
  try {
    await page.route(`**/clusters/${clusterId}/run-plan?**`, async (route) => {
      const plan = await (await route.fetch()).json();
      const turn = { source: 'measured', measured: 21 * 60, margin: 5 * 60, limits: 0, text: '', windowLeft: 36000, fitsNow: true };
      plan.order[0].turn = { ...turn, seconds: 41 * 60, scripts: 15 * 60, rebalance: null };
      plan.order[1].turn = { ...turn, seconds: 54 * 60, scripts: 0, rebalance: 28 * 60 };
      await route.fulfill({ json: plan });
    });
    await login(page);
    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    await page.getByTestId('cluster-run-pretend').click();
    const turns = page.getByTestId('cluster-run-turn');
    await expect(turns.nth(0)).toContainText('Turn: up to 41 min (longest measured 21 min + 5 min + pre/post scripts 15 min).');
    await expect(turns.nth(1)).toContainText(
      'Turn: up to 54 min (longest measured 21 min + 5 min + roles to their first preferred owner after the last node 28 min).');
  } finally {
    await page.unrouteAll({ behavior: 'ignoreErrors' });
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});

// A completed run keeps the manual commands of its last step in the database; its page must not offer them as if it had stopped
test('cluster run: a completed run does not say it stopped, nor how to roll back', async ({ page, request }) => {
  const { headers, clusterId, first, windows } = await cluster(request, `done-${Date.now()}`);
  try {
    const runId = (await (await request.post(`${API_URL}/api/v1/clusters/${clusterId}/runs`, { headers, data: { mode: 'confirm' } })).json()).id;
    await check(request, first);
    expect((await request.post(`${API_URL}/api/v1/cluster-runs/${runId}/confirm`, { headers, data: { step: 'drain', position: 1 } })).ok()).toBeTruthy();
    const long = Array.from({ length: 12 }, (_, i) => `NODE-WITH-A-LONG-NAME-${i} Up`).join(', ');
    await act(request, first, 'failed', { before: { nodes: long, rolesOnTarget: 1 }, after: { nodes: long, rolesOnTarget: 1 } });
    await page.setViewportSize({ width: 1280, height: 1000 });
    let ended = {};
    await page.route(`**/api/v1/cluster-runs/${runId}`, async (route) => {
      const run = await (await route.fetch()).json();
      await route.fulfill({ json: { ...run, ...ended } });
    });
    await login(page);
    await page.goto(`/clusters/${clusterId}/runs/${runId}`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('cluster-run-stopped')).toContainText(`Stopped at ${first}`);  // failed: with the commands
    // a long line of a step's state wraps instead of running out of the table
    expect(await page.getByTestId('cluster-run-node-1').locator('table').evaluate((el) => el.scrollWidth <= el.parentElement!.clientWidth)).toBe(true);
    ended = { state: 'finished', outcome: 'completed', reason: 'every node and step done', t: {} };
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('cluster-run-reason')).toContainText('every node and step done');
    await expect(page.getByTestId('cluster-run-stopped')).toHaveCount(0);
  } finally {
    await page.unrouteAll({ behavior: 'ignoreErrors' });
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});
