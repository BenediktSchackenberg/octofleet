import { test, expect, type Page, type Route } from '@playwright/test';

// Buttons that call the server show that they work (docs/UI-STYLE.md, "Actions that call the server"): Scan now is busy
// while its request runs and while the server scans, the source's row says "Scanning... 0:42" from the server's start
// time (also after a reload), the end is a toast and the row's new result; Refresh keeps the data on screen and then
// says "Updated hh:mm:ss"; the page polls only while a scan runs. Every API answer is a fixture; slow answers are held.

const user = { id: 'review-user', username: 'review', is_active: true, is_superuser: true, roles: ['admin'] };
const account = { id: '00000000-0000-0000-0000-0000000000a1', name: 'AD read account', kind: 'ad',
  username: 'svc-octofleet@example.com', scope: null };
const SOURCE_ID = '00000000-0000-0000-0000-0000000000b1';
const idle = {
  id: SOURCE_ID, name: 'Example domain', mode: 'ldap', domain: 'example.com', host: null, last_dc: 'dc02.example.com',
  base_dns: ['OU=Workstations,DC=example,DC=com'], enabled: true, running: false, scan_requested: false, running_started_at: null,
  credential_id: account.id, ldap_filter: null, search_scope: 'subtree', schedule_minutes: 60, stale_days: 90,
  last_result: { computers: 58, new: 3, removed: 1, full: true, dc: 'dc02.example.com', durationSeconds: 10.2 },
  last_run_at: '2026-12-15T08:00:00Z', last_skipped: [], last_error: null,
};
const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, json: body });
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

type State = { source: Record<string, unknown>; sourceGets: number; scanPosts: number; holdScan: number; scanStatus: number;
  holdSources: number; onSourcesGet?: (n: number) => void };

async function mockApi(page: Page, state: State) {
  await page.addInitScript((account) => {
    localStorage.setItem('token', 'synthetic-review-token');
    localStorage.setItem('user', JSON.stringify(account));
    localStorage.setItem('locale', 'en');
  }, user);
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return json(route, user);
    if (path.endsWith('/auth/permissions')) return json(route, { permissions: ['*'] });
    if (path.endsWith('/alerts') || path.endsWith('/alert-history')) return json(route, []);
    if (path.endsWith(`/discovery/sources/${SOURCE_ID}/scan`) && request.method() === 'POST') {
      state.scanPosts++;
      await sleep(state.holdScan);
      if (state.scanStatus !== 202) return json(route, { detail: 'Source not found' }, state.scanStatus);
      state.source = { ...state.source, scan_requested: true };
      return json(route, { status: 'queued' }, 202);
    }
    if (path.endsWith('/discovery/sources')) {
      state.sourceGets++;
      state.onSourcesGet?.(state.sourceGets);
      const answer = { sources: [state.source] };
      await sleep(state.holdSources);
      return json(route, answer);
    }
    if (path.endsWith('/discovery/credentials')) return json(route, { credentials: [account] });
    if (path.endsWith('/discovery/trusted-certificates')) return json(route, { certificates: [] });
    if (path.endsWith('/discovery/agent-sources')) return json(route, { sources: [] });
    if (path.endsWith('/discovery/status')) return json(route, { methods: [] });
    if (path.endsWith('/discovery/neighbor-groups')) return json(route, { groupIds: [] });
    if (path.endsWith('/discovery/probes')) return json(route, { enabled: false, jobs: [] });
    if (path.endsWith('/discovery/fingerprint')) return json(route, { enabled: false, ports: [], rate: 50, http: true, tls: true,
      snmp: { configured: false }, defaultPorts: [] });
    if (path.endsWith('/client-push/settings')) return json(route, { enabled: false });
    if (path.endsWith('/discovery/data-sources')) return json(route, {});
    if (path.endsWith('/discovery/rules')) return json(route, { rules: [] });
    if (path.endsWith('/discovery/ignore-rules')) return json(route, { rules: [], ignoredByHand: 0 });
    if (path.endsWith('/discovery/eol-overrides')) return json(route, { overrides: [], products: [] });
    return json(route, {});
  });
}

const newState = (over: Partial<State> = {}): State => ({ source: { ...idle }, sourceGets: 0, scanPosts: 0, holdScan: 0, scanStatus: 202,
  holdSources: 0, ...over });

test('AD Scan now: busy while it is sent, queued, "Scanning... 0:42" from the server start, then a toast and the new result', async ({ page }) => {
  const state = newState({ holdScan: 1500 });
  await mockApi(page, state);
  await page.goto('/settings/discovery/ad');
  const row = page.getByTestId(`discovery-source-${SOURCE_ID}`);
  const scan = page.getByTestId(`discovery-source-scan-${SOURCE_ID}`);
  await expect(row).toContainText('58 computers');
  await expect(scan).toBeEnabled();
  await expect(scan).not.toHaveAttribute('data-busy');
  // nothing runs: no polling at all
  const idleGets = state.sourceGets;
  await page.waitForTimeout(3500);
  expect(state.sourceGets).toBe(idleGets);

  await scan.click();
  // while the request is held: disabled, spinner, aria-busy - a second click does nothing
  await expect(scan).toHaveAttribute('data-busy', 'true');
  await expect(scan).toHaveAttribute('aria-busy', 'true');
  await expect(scan).toBeDisabled();
  await expect(scan.locator('svg.animate-spin')).toBeVisible();
  // queued: the server took it, no scan runs yet - the button stays busy, the row says so
  const running = page.getByTestId(`discovery-source-running-${SOURCE_ID}`);
  await expect(running).toHaveText('Scan requested - waiting to start...');
  await expect(scan).toHaveAttribute('data-busy', 'true');
  expect(state.scanPosts).toBe(1);

  // the scan starts (42 s ago, by the server's clock): the next poll shows it with its time
  state.source = { ...state.source, scan_requested: false, running: true, running_started_at: new Date(Date.now() - 42_000).toISOString() };
  await expect(running).toHaveText(/^Scanning\.\.\. 0:4\d$/, { timeout: 10_000 });
  const first = await running.textContent();
  await expect(running).not.toHaveText(first!, { timeout: 3000 }); // it counts on, every second
  await page.screenshot({ path: test.info().outputPath('ad-scanning.png') });

  // after a reload the time still counts from the server's start, not from the reload
  await page.reload();
  await expect(running).toHaveText(/^Scanning\.\.\. 0:(4[3-9]|5\d)$/);
  await expect(scan).toHaveAttribute('data-busy', 'true');

  // the scan ends: a toast with the result, the row's new result, the button back
  state.source = { ...state.source, running: false, running_started_at: null, last_run_at: new Date().toISOString(),
    last_result: { computers: 60, new: 2, removed: 0, full: false, dc: 'dc02.example.com', durationSeconds: 47 } };
  await expect(page.getByText('Example domain: scan finished')).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText('60 computers - changes only (delta), 47 s').first()).toBeVisible();
  await expect(row).toContainText('60 computers');
  await expect(running).toHaveCount(0);
  await expect(scan).toBeEnabled();
  await expect(scan).not.toHaveAttribute('data-busy');
  // and polling stops
  await page.waitForTimeout(1000);
  const after = state.sourceGets;
  await page.waitForTimeout(4000);
  expect(state.sourceGets).toBe(after);
});

test('AD Scan now: a refused request ends busy and says why', async ({ page }) => {
  const state = newState({ holdScan: 800, scanStatus: 404 });
  await mockApi(page, state);
  await page.goto('/settings/discovery/ad');
  const scan = page.getByTestId(`discovery-source-scan-${SOURCE_ID}`);
  await expect(scan).toBeEnabled();
  await scan.click();
  await expect(scan).toHaveAttribute('data-busy', 'true');
  await expect(page.getByText('Source not found')).toBeVisible();
  await expect(scan).toBeEnabled();
  await expect(scan).not.toHaveAttribute('data-busy');
  await expect(page.getByTestId(`discovery-source-running-${SOURCE_ID}`)).toHaveCount(0);
});

test('a scan that ends with an error: the toast stays and names the error', async ({ page }) => {
  const state = newState({ source: { ...idle, running: true, running_started_at: new Date(Date.now() - 5000).toISOString() } });
  await mockApi(page, state);
  await page.goto('/settings/discovery/ad');
  await expect(page.getByTestId(`discovery-source-running-${SOURCE_ID}`)).toHaveText(/^Scanning\.\.\. 0:(0[5-9]|[1-5]\d)$/);  // from the server's start; a slow page shows it later
  state.source = { ...state.source, running: false, running_started_at: null, last_error: 'No domain controller answered' };
  await expect(page.getByText('Example domain: the scan ended with an error')).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText('No domain controller answered').first()).toBeVisible();
});

test('Refresh keeps the cards on screen while it loads, then says when it updated', async ({ page }) => {
  const state = newState();
  await mockApi(page, state);
  await page.goto('/settings/discovery');
  const refresh = page.getByTestId('refresh');
  const card = page.getByTestId('discovery-card-ad');
  await expect(page.getByTestId('discovery-card-ad-state')).toHaveText('On');
  await expect(page.getByTestId('refresh-updated')).toHaveCount(0);
  state.holdSources = 1500;
  await refresh.click();
  await expect(refresh).toHaveAttribute('data-busy', 'true');
  await expect(refresh).toBeDisabled();
  // the old data stays: no flash to "-" or a loading line
  await expect(page.getByTestId('discovery-card-ad-state')).toHaveText('On');
  await expect(card).not.toContainText('Loading');
  await page.screenshot({ path: test.info().outputPath('overview-refreshing.png') });
  await expect(page.getByTestId('refresh-updated')).toHaveText(/^Updated \d{1,2}:\d{2}:\d{2}/);
  await expect(refresh).not.toHaveAttribute('data-busy');
  await expect(refresh).toBeEnabled();
});

test('the Active Directory card shows a running scan with its time', async ({ page }) => {
  const state = newState({ source: { ...idle, running: true, running_started_at: new Date(Date.now() - 125_000).toISOString() } });
  await mockApi(page, state);
  await page.goto('/settings/discovery');
  await expect(page.getByTestId('discovery-card-ad-running')).toHaveText(/^Scanning\.\.\. 2:(0[5-9]|[1-5]\d)$/);  // from the server's start; a slow page shows it later
  for (const theme of ['light', 'dark']) {
    await page.evaluate((theme) => { document.documentElement.classList.toggle('dark', theme === 'dark'); document.documentElement.classList.toggle('light', theme === 'light'); }, theme);
    await page.getByTestId('discovery-overview').screenshot({ path: test.info().outputPath(`overview-scanning-${theme}.png`) });
  }
});
