import { test, expect } from '@playwright/test';
import { act, check, cluster } from './cluster-run-agent';
import { API_URL, runAlone, answerPrompt } from './helpers';

// not while spec 146 has Settings -> Failover clusters Off (a run is refused then)
runAlone('failover-clusters');

// A confirmed run: the plan with its options, the fresh check of each changing step on the run page with the command
// and the checks, the click, the record with who clicked and the state before and after, and a step that fails: the
// run stops, the node is left as it is, the manual commands are shown and copyable. Light and dark.
for (const scheme of ['light', 'dark'] as const) {
test(`cluster run: confirmed run, step by step, stops with the manual commands (${scheme})`, async ({ page, request, context }) => {
  const { headers, clusterId, first, windows } = await cluster(request, `${scheme}-${Date.now()}`);
  try {
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 1400, height: 1000 });
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);

    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    const section = page.getByTestId('cluster-runs');
    await expect(section.getByTestId('cluster-run-kill-cluster')).toContainText('Off');
    await section.getByTestId('cluster-run-confirm').click();
    const planPanel = section.getByTestId('cluster-run-plan');
    await expect(planPanel).toContainText('Plan of the confirmed run');
    await expect(planPanel).toContainText('the run waits for your click');
    await expect(planPanel.getByTestId('cluster-run-options')).toContainText('-MaxRetriesPerNode');
    await planPanel.getByTestId('cluster-run-maxRetriesPerNode').fill('1');
    // staged (install first, then the rolling restarts): off by default
    await expect(planPanel.getByTestId('cluster-run-staged')).not.toBeChecked();
    await expect(planPanel.getByTestId('cluster-run-staged-on-fail')).toHaveCount(0);
    await planPanel.screenshot({ path: `screenshots/cluster-run-confirm-plan-${scheme}.png` });
    await planPanel.getByTestId('cluster-run-start').click();
    await expect(page).toHaveURL(new RegExp(`/clusters/${clusterId}/runs/[0-9a-f-]{36}$`));
    await expect(page.getByTestId('cluster-run-confirm-line')).toBeVisible();

    // drain: the fresh check, then the click
    expect(await check(request, first)).toBe('drain');
    const waiting = page.getByTestId('cluster-run-waiting');
    await expect(waiting).toContainText(`Waiting for you: Drain on ${first}`, { timeout: 15_000 });
    await expect(waiting.getByTestId('cluster-run-waiting-command')).toContainText(`Suspend-ClusterNode -Name '${first}' -Drain -Wait`);
    await expect(waiting.getByTestId('cluster-run-checks')).toContainText('Every other node is Up');
    await page.screenshot({ path: `screenshots/cluster-run-confirm-waiting-${scheme}.png`, fullPage: true });
    await waiting.getByTestId('cluster-run-confirm-step').click();
    await expect(page.getByText(`Drain on ${first} confirmed`)).toBeVisible();
    await act(request, first);
    // storage maintenance: not S2D - skipped without a click; install: nothing waits - skipped after the click
    expect(await check(request, first, 'skip')).toBe('maintenance_on');
    expect(await check(request, first)).toBe('install');
    await expect(waiting).toContainText(`Install updates on ${first}`, { timeout: 15_000 });
    await waiting.getByTestId('cluster-run-confirm-step').click();
    expect(await check(request, first, 'skip')).toBe('maintenance_off');
    expect(await check(request, first)).toBe('resume');
    await expect(waiting).toContainText(`Resume (roles stay where they are) on ${first}`, { timeout: 15_000 });
    await waiting.getByTestId('cluster-run-confirm-step').click();
    await act(request, first, 'failed');

    // stopped: the node is left as it is, the commands to go on by hand
    const stopped = page.getByTestId('cluster-run-stopped');
    await expect(stopped).toContainText(`Stopped at ${first}, step Resume (roles stay where they are)`, { timeout: 15_000 });
    await expect(stopped).toContainText('the node is still Paused after 600 s (fixture)');
    await expect(stopped.getByTestId('cluster-run-manual-continue')).toContainText(`Resume-ClusterNode -Name '${first}' -Failback NoFailBack`);
    await expect(stopped.getByTestId('cluster-run-manual-rollback')).toContainText(`-Failback Immediate`);
    await stopped.getByTestId('cluster-run-manual-continue').getByRole('button').click();
    await expect(page.getByText('The commands are in the clipboard')).toBeVisible();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toContain(`Resume-ClusterNode -Name '${first}' -Failback NoFailBack`);
    await expect(page.getByRole('heading', { level: 1 })).toContainText('failed');
    await expect(page.getByTestId('cluster-run-stop')).toHaveCount(0);

    // the record: who clicked, each step's result with the state before and after
    const node = page.getByTestId('cluster-run-node-1');
    await expect(node.getByTestId('cluster-run-done-confirm-drain')).toContainText('Confirmed by');
    await expect(node.getByTestId('cluster-run-done-step_result-drain')).toContainText('done');
    await expect(node.getByTestId('cluster-run-done-step_result-drain').getByTestId('cluster-run-before-after')).toContainText('roles on the node: 1');
    await expect(node.getByTestId('cluster-run-done-step_result-install')).toContainText('skipped');
    await expect(node.getByTestId('cluster-run-done-step_result-drain').getByTestId('cluster-run-drained')).toHaveText('Roles moved off the node (1): Cluster Group');
    await expect(node.getByTestId('cluster-run-done-step_result-resume')).toContainText('failed');
    await expect(node.getByTestId('cluster-run-done-step_result-resume').getByTestId('cluster-run-error-output'))
      .toContainText('resume: the node is not in a state to do this (fixture)');
    await expect(page.getByTestId('cluster-run-plan-order').getByRole('row').nth(1)).toContainText('Resume (roles stay where they are): failed');
    await expect(page.getByTestId('cluster-run-plan-order').getByRole('row').nth(2)).toContainText('not reached');
    // a failed result is red, not the text colour
    const textColor = await page.locator('body').evaluate((el) => getComputedStyle(el).color);
    const failed = node.getByTestId('cluster-run-done-step_result-resume').getByText('failed', { exact: true });
    expect(await failed.evaluate((el) => getComputedStyle(el).color)).not.toBe(textColor);
    await page.screenshot({ path: `screenshots/cluster-run-confirm-stopped-${scheme}.png`, fullPage: true });
  } finally {
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});
}

// After the restart: the cluster healthy, then the update check - its values before -> after on the run page; a failed
// check stops the run before the roles move back (they stay where they are), with the commands to compare by hand
test('cluster run: the update check after the restart, its values, a failed check stops before the roles move back', async ({ page, request }) => {
  const { headers, clusterId, first, windows } = await cluster(request, `upd-${Date.now()}`);
  try {
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    const started = await request.post(`${API_URL}/api/v1/clusters/${clusterId}/runs`, { headers, data: { mode: 'confirm' } });
    expect(started.ok()).toBeTruthy();
    const runId = (await started.json()).id as string;
    const click = async (step: string) => {
      const r = await request.post(`${API_URL}/api/v1/cluster-runs/${runId}/confirm`, { headers, data: { step, position: 1 } });
      expect(r.ok()).toBeTruthy();
    };
    expect(await check(request, first)).toBe('drain');
    await click('drain');
    await act(request, first);
    expect(await check(request, first, 'skip')).toBe('maintenance_on');
    expect(await check(request, first)).toBe('install');
    await click('install');
    expect(await check(request, first, 'skip')).toBe('maintenance_off');
    expect(await check(request, first)).toBe('resume');
    await click('resume');
    expect(await act(request, first)).toBe('resume');
    expect(await act(request, first)).toBe('wait_healthy');
    expect(await act(request, first, 'failed', {
      reason: 'No restart is pending: yes - Windows Update: RebootRequired (expected no); the roles are not moved back, the node is left as it is',
      updateValues: ['build: 20348.2849 -> 20348.2849', 'installed by the run: none (restart only)', 'restart pending: yes',
                     'scan (WSUS https://wsus.example.test:8531): 0 pending, 412 installed, 38.0 s'],
    })).toBe('update_check');

    await page.goto(`/clusters/${clusterId}/runs/${runId}`, { waitUntil: 'domcontentloaded' });
    const stopped = page.getByTestId('cluster-run-stopped');
    await expect(stopped).toContainText(`Stopped at ${first}, step Check the updates`);
    await expect(stopped).toContainText('the roles are not moved back');
    const result = page.getByTestId('cluster-run-node-1').getByTestId('cluster-run-done-step_result-update_check');
    await expect(result.getByTestId('cluster-run-update-values')).toContainText('build: 20348.2849 -> 20348.2849');
    await expect(result.getByTestId('cluster-run-update-values')).toContainText('restart pending: yes');
    // the roles were not moved back: the failback is not reached
    await expect(page.getByTestId('cluster-run-plan-order').getByRole('row').nth(1)).toContainText('Check the updates: failed');
    await page.screenshot({ path: 'screenshots/cluster-run-update-check-failed.png', fullPage: true });
  } finally {
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});

// The kill switches: the cluster's on the cluster page (a reason asked for), shown in the plan as the reason a confirmed
// run may not start, and the global one in Settings -> Failover clusters, shown on every cluster page
test('cluster run: kill switches of the cluster and of all clusters', async ({ page, request }) => {
  const { headers, clusterId, windows } = await cluster(request, `kill-${Date.now()}`);
  try {
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    const line = page.getByTestId('cluster-run-kill-cluster');
    await line.getByTestId('cluster-run-kill-cluster-on').click();
    await answerPrompt(page, 'cluster-run-kill-cluster-prompt', 'storage alarm (e2e)', 'Turn on the kill switch of this cluster?');
    await expect(page.getByText('Kill switch on')).toBeVisible();
    await expect(line).toHaveAttribute('data-on', 'true');
    await expect(line).toContainText('storage alarm (e2e)');
    await page.getByTestId('cluster-run-confirm').click();
    await expect(page.getByTestId('cluster-run-refusals')).toContainText('A kill switch is on: no run that changes the cluster starts.');
    await expect(page.getByTestId('cluster-run-start')).toBeDisabled();
    await line.getByTestId('cluster-run-kill-cluster-off').click();
    await expect(line).toHaveAttribute('data-on', 'false');

    await page.goto('/settings/failover-clusters', { waitUntil: 'domcontentloaded' });
    const global = page.getByTestId('cluster-run-kill-global');
    await expect(global).toContainText('Kill switch of all clusters');
    await global.getByTestId('cluster-run-kill-global-on').click();
    await answerPrompt(page, 'cluster-run-kill-global-prompt', 'maintenance freeze (e2e)', 'Turn on the kill switch of all clusters?');
    await expect(global).toHaveAttribute('data-on', 'true');
    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('cluster-run-kill-global-on')).toContainText('The kill switch of all clusters is on');
  } finally {
    await request.put(`${API_URL}/api/v1/settings/cluster-runs/kill-switch`, { headers, data: { on: false } });
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});

// C8-14 / C8-15 (lab 2026-12-19): after the run's drain the cluster page says its read is older than the run's change;
// the run stopped after its drain holds every install of the cluster, the page says why, and whoever may run clusters
// releases the hold with a reason
test('cluster run: the cluster page says the read is older than the drain, the stopped run holds the installs', async ({ page, request }) => {
  const { headers, clusterId, first, windows } = await cluster(request, `hold-${Date.now()}`);
  try {
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    const started = await request.post(`${API_URL}/api/v1/clusters/${clusterId}/runs`, { headers, data: { mode: 'confirm' } });
    expect(started.ok()).toBeTruthy();
    const runId = (await started.json()).id as string;
    expect(await check(request, first)).toBe('drain');
    expect((await request.post(`${API_URL}/api/v1/cluster-runs/${runId}/confirm`, { headers, data: { step: 'drain', position: 1 } })).ok()).toBeTruthy();
    expect(await act(request, first)).toBe('drain');

    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    const age = page.getByTestId('cluster-read-age');
    await expect(age).toHaveAttribute('data-changed', 'true');
    await expect(age).toContainText(/Cluster read as of .+ \(\d+ min ago\)/);
    await expect(age).toContainText(`a cluster run changed the cluster since (Drain of ${first}`);
    await expect(age.getByRole('link')).toHaveAttribute('href', `/clusters/${clusterId}/runs/${runId}`);

    // the run stops after its drain: every install of the cluster is held until a read shows it healthy
    expect((await request.post(`${API_URL}/api/v1/cluster-runs/${runId}/stop`, { headers })).ok()).toBeTruthy();
    await page.reload({ waitUntil: 'domcontentloaded' });
    const hold = page.getByTestId('cluster-install-hold');
    await expect(hold).toContainText('Installs held on every node');
    await expect(hold).toContainText(`may have left ${first} changed`);
    await expect(hold.getByTestId('cluster-read-age')).toHaveAttribute('data-changed', 'true');
    await hold.getByTestId('cluster-install-hold-clear').click();
    await answerPrompt(page, 'cluster-hold-clear-prompt', 'NODE checked by hand: Up, storage healthy (e2e)', 'Release the hold of the run?');
    await expect(page.getByText('The run no longer holds the installs')).toBeVisible();
    await expect(page.getByTestId('cluster-install-hold')).toHaveCount(0);
    // the read is still older than the drain: the page keeps saying so
    await expect(page.getByTestId('cluster-read-age')).toHaveAttribute('data-changed', 'true');
  } finally {
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});
