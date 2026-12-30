import { test, expect } from '@playwright/test';
import { act, check, cluster } from './cluster-run-agent';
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
