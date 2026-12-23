import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders, fetchRouted } from './helpers';

// Windows updates: a list older than 6 h is marked and the installation searches first; "Install
// updates" leaves the Defender signatures out and says so; the toast after the installation is one
// sentence, not the agent's JSON (the job output starts with the agent's header line); the job page
// shows the same sentence with the raw output behind "Show raw"; the node's Updates tab lists what
// the installations did (also "already installed" / "replaced").

// Per-run KBs: the catalog approval is global (installations need approved updates where that applies)
const R = String(Date.now()).slice(-5);
const CU = `KB51${R}`, MSRT = `KB52${R}`, NEW = `KB53${R}`, NEWER = `KB54${R}`;
const HEX = Date.now().toString(16).slice(-8).padStart(8, '0');
const DRIVER = `UPDATE-${HEX}`, DRIVER_ID = `${HEX}-1111-4222-8333-944455556666`;
const header = '=== MAIN COMMAND ===';
const resultObject = {
  installed: [NEW], failed: [], reboot_required: false, error: null, search_after: 'succeeded', search_before: 'succeeded',
  note: `${CU} replaced by ${NEWER}; ${MSRT} already installed (2026-12-01)`,
  outcomes: {
    [CU]: { outcome: 'replaced', replaced_by: NEWER, date: null },
    [MSRT]: { outcome: 'already_installed', replaced_by: null, date: '2026-12-01T15:29:00Z' },
    [NEW]: { outcome: 'installed', replaced_by: null, date: null },
  },
  details: { [NEW]: { result_code: 2, hresult: '0x00000000', source: 'installer', hint: null } },
};
const output = `${header}\n${JSON.stringify(resultObject)}\n`;
const sentence = `1 update installed: ${NEW}; ${MSRT} already installed; ${CU} replaced by ${NEWER} - no reboot needed`;

async function approve(request: import('@playwright/test').APIRequestContext, headers: Record<string, string>, kb: string) {
  const r = await request.get(`${API_URL}/api/v1/patches/catalog`, { headers, params: { search: kb } });
  expect(r.ok()).toBeTruthy();
  const entry = (await r.json()).items.find((p: any) => p.kb_id === kb);
  expect((await request.patch(`${API_URL}/api/v1/patches/catalog/${entry.id}/approve`, { headers })).ok()).toBeTruthy();
}

async function windowsNode(request: import('@playwright/test').APIRequestContext, hostname: string) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers, data: { hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows 11 Pro' } } },
  })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers, data: {
    node_id: hostname, scan: { status: 'succeeded', source: 'windows_update', result_code: 2 },
    patches: [
      { kb_id: 'KB2267602', title: 'Security Intelligence Update for Microsoft Defender Antivirus - KB2267602 (Version 1.463.277.0)', severity: 'low', category: 'security', reboot_behavior: 'never', update_id: 'aaaaaaaa-0000-4000-8000-000000000001' },
      { kb_id: CU, title: `2026-11 Cumulative Update for Windows 11 Version 25H2 for x64-based Systems (${CU})`, severity: 'critical', category: 'security', reboot_behavior: 'always', update_id: 'bbbbbbbb-0000-4000-8000-000000000002' },
      { kb_id: MSRT, title: `Windows Malicious Software Removal Tool x64 - v5.137 (${MSRT})`, severity: 'moderate', category: 'security', reboot_behavior: 'never', update_id: 'cccccccc-0000-4000-8000-000000000003' },
      { kb_id: DRIVER, title: 'Intel - Display - 31.0.101.5186', severity: 'moderate', category: 'driver', reboot_behavior: 'can', update_id: DRIVER_ID },
    ],
  } })).ok()).toBeTruthy();
  for (const kb of [CU, MSRT, DRIVER]) await approve(request, headers, kb);
  const node = await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers });
  return { headers, uuid: (await node.json()).id as string };
}

test('Windows Updates tab: stale list, search first, Defender left out, readable result', async ({ page, request }) => {
  const hostname = `e2e-win-stale-${Date.now()}`;
  await windowsNode(request, hostname);
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));

  // The last search 7 h ago (the stored one is from now; the page reads it from this route)
  const scannedAt = new Date(Date.now() - 7 * 3_600_000).toISOString();
  await page.route('**/api/v1/patches/scan-status/**', async (route) => {
    const real = await fetchRouted(route);
    if (real) await route.fulfill({ response: real.response, json: { data: { ...real.json.data, scanned_at: scannedAt } } });
  });
  // The job: capture what the page sends, answer with the agent's real output format
  let sent: Record<string, any> | null = null;
  await page.route('**/api/v1/jobs', async (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    sent = route.request().postDataJSON();
    await route.fulfill({ json: { id: '00000000-0000-4000-8000-0000000000aa' } });
  });
  await page.route('**/api/v1/jobs/00000000-0000-4000-8000-0000000000aa', (route) =>
    route.fulfill({ json: { instances: [{ status: 'success', stdout: output, stderr: '' }] } }));

  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const panel = page.getByRole('tabpanel').first();
  await expect(panel.getByTestId('patch-scan-age')).toHaveText('- 7 h ago, may be out of date');
  await expect(panel.getByTestId('patch-scan-age')).toHaveClass(/text-amber-500/);

  await panel.getByRole('button', { name: /^Install updates/ }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('The agent installs 3 updates');
  await expect(dialog).not.toContainText('KB2267602, ');
  await expect(dialog).toContainText('the agent searches for updates first');
  await expect(dialog).toContainText('1 Defender signature update is not included');
  await dialog.getByRole('button', { name: /^Install updates/ }).click();

  // one sentence in the toast, no JSON
  const toast = page.locator('[data-sonner-toast]').filter({ hasText: 'Updates installed' });
  await expect(toast).toContainText(sentence, { timeout: 20_000 });
  await expect(toast).not.toContainText('{');
  expect(sent).not.toBeNull();
  const data = (sent as any).commandData;
  expect((sent as any).commandType).toBe('patch_install');
  expect([...data.kb_ids].sort()).toEqual([CU, MSRT, DRIVER].sort());   // list order, Defender left out
  expect(data.search_first).toBe(true);
  expect(data.update_ids).toEqual({
    [CU]: 'bbbbbbbb-0000-4000-8000-000000000002', [MSRT]: 'cccccccc-0000-4000-8000-000000000003', [DRIVER]: DRIVER_ID,
  });
});

test('Windows Updates tab: a fresh list is not marked and installs without searching first', async ({ page, request }) => {
  const hostname = `e2e-win-fresh-${Date.now()}`;
  await windowsNode(request, hostname);
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  let sent: Record<string, any> | null = null;
  await page.route('**/api/v1/jobs', async (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    sent = route.request().postDataJSON();
    await route.fulfill({ status: 403, json: { detail: 'test stops here' } });
  });
  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const panel = page.getByRole('tabpanel').first();
  await expect(panel.getByTestId('patch-scan-age')).toHaveText(/^- \d+ min ago$/);
  await panel.getByRole('button', { name: /^Install updates/ }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).not.toContainText('searches for updates first');
  await dialog.getByRole('button', { name: /^Install updates/ }).click();
  await expect.poll(() => sent).not.toBeNull();
  expect((sent as any).commandData.search_first).toBeUndefined();
});

test('job page and Updates tab: the installation result in words, raw output on request', async ({ page, request }) => {
  const hostname = `e2e-win-result-${Date.now()}`;
  const { headers, uuid } = await windowsNode(request, hostname);
  const created = await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
    name: 'Install updates', targetType: 'device', targetId: uuid, commandType: 'patch_install',
    commandData: { kb_ids: [CU, MSRT] },
  } });
  expect(created.ok()).toBeTruthy();
  const jobId = (await created.json()).id;
  const pending = await (await request.get(`${API_URL}/api/v1/jobs/pending/${hostname}`, { headers })).json();
  const job = (pending.jobs ?? pending).find((j: any) => String(j.jobId) === jobId);
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${job.instanceId}/result`, { headers, data: {
    success: true, exitCode: 0, stdout: output, stderr: '',
  } })).ok()).toBeTruthy();

  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/jobs/${jobId}`, { waitUntil: 'domcontentloaded' });
  await page.locator('tbody tr', { has: page.getByRole('link', { name: hostname }) }).click();
  const result = page.getByTestId('patch-output');
  await expect(result).toContainText(sentence);
  await expect(result.locator('pre')).toHaveCount(0);
  await result.getByRole('button', { name: 'Show raw' }).click();
  await expect(result.locator('pre')).toContainText('"outcomes"');
  await expect(result.locator('pre')).toContainText(header);

  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const outcomes = page.getByTestId('install-outcomes');
  await expect(outcomes).toContainText('Installations from Octofleet (3)');
  await expect(outcomes).toContainText(`Replaced by ${NEWER}`);
  await expect(outcomes).toContainText('Already installed (on');
  await expect(outcomes.getByRole('link', { name: 'Open job' }).first()).toHaveAttribute('href', `/jobs/${jobId}`);
  // title and type as in "Installed updates"; an update no source names shows "-" for both
  const cuOutcome = outcomes.locator('tbody tr', { hasText: CU });
  await expect(cuOutcome.getByTestId('outcome-title')).toHaveText(`2026-11 Cumulative Update for Windows 11 Version 25H2 for x64-based Systems (${CU})`);
  await expect(cuOutcome.getByTestId('outcome-type')).toHaveText('Cumulative update');
  await expect(outcomes.locator('tbody tr', { hasText: MSRT }).getByTestId('outcome-type')).toHaveText('Security update');
  const newOutcome = outcomes.locator('tbody tr', { hasText: NEW });
  await expect(newOutcome.getByTestId('outcome-title')).toHaveText('-');
  await expect(newOutcome.getByTestId('outcome-type')).toHaveText('-');
});

test('a cancelled installation: the failed update with what its code means, the rest "not started" (no 0x00000000)', async ({ page, request }) => {
  // seen 2026-12-11 (agents before 0.10.0.N): SQL Server setup refused to run after the cumulative update in the same
  // installation (0x8024000B), Windows cancelled the update after it (result code 0)
  const hostname = `e2e-win-cancelled-${Date.now()}`;
  const { headers, uuid } = await windowsNode(request, hostname);
  const created = await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
    name: 'Install updates', targetType: 'device', targetId: uuid, commandType: 'patch_install',
    // approved for this node by the request: unknown KBs are not approved (409 otherwise)
    commandData: { kb_ids: ['KB9930001', 'KB9930002', 'KB9930003'], approveForNode: true },
  } });
  expect(created.ok()).toBeTruthy();
  const jobId = (await created.json()).id;
  const pending = await (await request.get(`${API_URL}/api/v1/jobs/pending/${hostname}`, { headers })).json();
  const job = (pending.jobs ?? pending).find((j: any) => String(j.jobId) === jobId);
  const stdout = '=== MAIN COMMAND ===\n' + JSON.stringify({
    installed: ['KB9930001'], failed: ['KB9930002', 'KB9930003'], reboot_required: false, error: null,
    outcomes: { KB9930001: { outcome: 'installed' }, KB9930002: { outcome: 'failed' }, KB9930003: { outcome: 'failed' } },
    details: {
      KB9930001: { result_code: 2, hresult: '0x00000000', source: 'installer', hint: null },
      KB9930002: { result_code: 5, hresult: '0x8024000B', source: 'installer', hint: null },
      KB9930003: { result_code: 0, hresult: '0x00000000', source: 'installer', hint: null },
    },
  }) + '\n';
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${job.instanceId}/result`, { headers, data: {
    success: false, exitCode: 1, stdout, stderr: '',
  } })).ok()).toBeTruthy();

  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/jobs/${jobId}`, { waitUntil: 'domcontentloaded' });
  await page.locator('tbody tr', { has: page.getByRole('link', { name: hostname }) }).click();
  const result = page.getByTestId('patch-output');
  await expect(result).toContainText('KB9930002 failed (0x8024000B): the installation was cancelled');
  await expect(result).toContainText('KB9930003 not started (Windows stopped the installation after KB9930002 failed; install again)');
  await expect(result).not.toContainText('0x00000000');

  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const outcomes = page.getByTestId('install-outcomes');
  await expect(outcomes).toContainText('Installations from Octofleet (3)');
  await expect(outcomes.locator('tr', { hasText: 'KB9930003' })).toContainText('Not started');
  await expect(outcomes.locator('tr', { hasText: 'KB9930002' })).toContainText('0x8024000B');
  await expect(outcomes).not.toContainText('0x00000000');
});

test('error codes explained: symbol and what to do, Windows\' own text for unknown codes, also in the update history', async ({ page, request }) => {
  const hostname = `e2e-win-codes-${Date.now()}`;
  const { headers, uuid } = await windowsNode(request, hostname);
  const created = await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
    name: 'Install updates', targetType: 'device', targetId: uuid, commandType: 'patch_install',
    commandData: { kb_ids: ['KB9940001', 'KB9940002', 'KB9940004', 'KB9940005'], approveForNode: true },
  } });
  expect(created.ok()).toBeTruthy();
  const jobId = (await created.json()).id;
  const pending = await (await request.get(`${API_URL}/api/v1/jobs/pending/${hostname}`, { headers })).json();
  const job = (pending.jobs ?? pending).find((j: any) => String(j.jobId) === jobId);
  // KB9940001: a code the server's table knows (disk full); KB9940002: one it does not know, with Windows' message;
  // KB9940004: no repair source (WSUS clients), its own advice instead of the plain DISM repair;
  // KB9940005: not in the table, but looked up in Microsoft's list
  const stdout = '=== MAIN COMMAND ===\n' + JSON.stringify({
    installed: [], failed: ['KB9940001', 'KB9940002', 'KB9940004', 'KB9940005'], reboot_required: false, error: null,
    outcomes: { KB9940001: { outcome: 'failed' }, KB9940002: { outcome: 'failed' }, KB9940004: { outcome: 'failed' }, KB9940005: { outcome: 'failed' } },
    details: {
      KB9940001: { result_code: 4, hresult: '0x80070070', source: 'installer', hint: null, hresult_text: 'Nicht genügend Speicher.' },
      KB9940002: { result_code: 4, hresult: '0x8BADF00D', source: 'installer', hint: null, hresult_text: 'Der Vorgang ist fehlgeschlagen.' },
      KB9940004: { result_code: 4, hresult: '0x800F081F', source: 'installer', hint: null, hresult_text: null },
      KB9940005: { result_code: 4, hresult: '0x800713A5', source: 'installer', hint: null, hresult_text: null },
    },
  }) + '\n';
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${job.instanceId}/result`, { headers, data: {
    success: false, exitCode: 1, stdout, stderr: '',
  } })).ok()).toBeTruthy();
  // a failed history entry with its code (agents with error texts)
  expect((await request.post(`${API_URL}/api/v1/inventory/hotfixes`, { headers, data: {
    hostname, nodeId: hostname, hotfixes: [],
    updateHistory: [{ updateId: 'cu-1', kbId: 'KB9940003', title: '2026-12 Cumulative Update (KB9940003)',
      installedOn: '2026-12-10T08:00:00Z', operation: 'Installation', resultCode: 'Failed',
      hresult: '0x8024402C', hresultText: 'Der Servername konnte nicht aufgelöst werden.' }],
  } })).ok()).toBeTruthy();

  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/jobs/${jobId}`, { waitUntil: 'domcontentloaded' });
  // the closed run shows why it failed as the same sentence, not the agent's result object
  const reason = page.getByTestId('run-reason');
  await expect(reason).toContainText('KB9940004 failed (0x800F081F): Windows found no files to repair the component store');
  await expect(reason).not.toContainText('{');
  await page.locator('tbody tr', { has: page.getByRole('link', { name: hostname }) }).click();
  await expect(reason).toHaveCount(0);
  const result = page.getByTestId('patch-output');
  // what to do for a frequent code; the table's meaning wins over Windows' text
  await expect(result).toContainText('KB9940001 failed (0x80070070): the disk is full: free space on the system drive, then install again');
  await expect(result).not.toContainText('Nicht genügend Speicher');
  // a code the table does not know: Windows' own message, marked as such
  await expect(result).toContainText('KB9940002 failed (0x8BADF00D): Windows: Der Vorgang ist fehlgeschlagen.');
  // looked up once the page shows it: Microsoft's description
  await expect(result).toContainText('KB9940005 failed (0x800713A5): The cluster log is corrupt');
  // no repair source: allow Windows Update as source or give DISM one, not the plain repair (fails the same way)
  await expect(result).toContainText('KB9940004 failed (0x800F081F): Windows found no files to repair the component store (often on WSUS clients): allow Windows Update as repair source');
  await expect(result).toContainText('/RestoreHealth /Source:wim:<path>\\install.wim:<index> /LimitAccess');

  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const outcomes = page.getByTestId('install-outcomes');
  const disk = outcomes.locator('tr', { hasText: 'KB9940001' });
  await expect(disk.getByTestId('outcome-code')).toHaveText('0x80070070');
  await expect(disk.getByTestId('outcome-code')).toHaveAttribute('title', 'ERROR_DISK_FULL: The disk is full');
  await expect(disk.getByTestId('outcome-hint')).toHaveText('the disk is full: free space on the system drive, then install again');
  await expect(outcomes.locator('tr', { hasText: 'KB9940002' }).getByTestId('outcome-hint')).toHaveText('Windows: Der Vorgang ist fehlgeschlagen.');
  const looked = outcomes.locator('tr', { hasText: 'KB9940005' });
  await expect(looked.getByTestId('outcome-code')).toHaveAttribute('title', 'ERROR_CLUSTERLOG_CORRUPT: The cluster log is corrupt');
  await expect(looked.getByTestId('outcome-hint')).toHaveText('The cluster log is corrupt');

  await page.goto(`/nodes/${hostname}?tab=updates&updates=history`, { waitUntil: 'domcontentloaded' });
  const code = page.locator('tr', { hasText: 'KB9940003' }).getByTestId('history-code');
  await expect(code).toContainText('0x8024402C');
  await expect(code).toContainText('no connection to the update server: check DNS, proxy and firewall on the node');
  await expect(code).toHaveAttribute('title', /^WU_E_PT_WINHTTP_NAME_NOT_RESOLVED: /);
});

test('Updates tab: an update without a KB shows "-" (its ID as hover text), type Driver, no severity; texts name it by title', async ({ page, request }) => {
  const hostname = `e2e-win-kbless-${Date.now()}`;
  const { headers, uuid } = await windowsNode(request, hostname);
  const TITLE = 'Intel - Display - 31.0.101.5186';
  const installed = (titles?: Record<string, string>) => `${header}\n${JSON.stringify({
    installed: [DRIVER], failed: [], reboot_required: false, error: null, note: null,
    outcomes: { [DRIVER]: { outcome: 'installed', replaced_by: null, date: null } }, details: {}, ...(titles ? { titles } : {}),
  })}\n`;
  // a finished job of an agent from 0.9.51 (its result names the update by title)
  const created = await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
    name: 'Install updates', targetType: 'device', targetId: uuid, commandType: 'patch_install', commandData: { kb_ids: [DRIVER] },
  } });
  expect(created.ok()).toBeTruthy();
  const jobId = (await created.json()).id;
  const pending = await (await request.get(`${API_URL}/api/v1/jobs/pending/${hostname}`, { headers })).json();
  const job = (pending.jobs ?? pending).find((j: any) => String(j.jobId) === jobId);
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${job.instanceId}/result`, { headers, data: {
    success: true, exitCode: 0, stdout: installed({ [DRIVER]: TITLE }), stderr: '',
  } })).ok()).toBeTruthy();

  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  // the toast of an older agent's result (no titles): the page's own list names it
  await page.route('**/api/v1/jobs', async (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    await route.fulfill({ json: { id: '00000000-0000-4000-8000-0000000000bb' } });
  });
  await page.route('**/api/v1/jobs/00000000-0000-4000-8000-0000000000bb', (route) =>
    route.fulfill({ json: { instances: [{ status: 'success', stdout: installed(), stderr: '' }] } }));
  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });

  const row = page.getByTestId('available-updates').locator('tbody tr', { hasText: TITLE });
  await expect(row.getByTestId('kb-none')).toHaveText('-');
  await expect(row.getByTestId('kb-none')).toHaveAttribute('title', DRIVER_ID);
  await expect(row).not.toContainText(DRIVER);
  await expect(row.locator('td').nth(3)).toHaveText('Driver');
  await expect(row.locator('td').last()).toHaveText('-');      // no MSRC severity, none made up
  // a KB update keeps its KB and severity
  const cuRow = page.getByTestId('available-updates').locator('tbody tr', { hasText: CU });
  await expect(cuRow.locator('td').nth(1)).toHaveText(CU);
  await expect(cuRow.locator('td').last()).toHaveText('critical');

  const outcomes = page.getByTestId('install-outcomes');
  await expect(outcomes.getByTestId('outcome-title')).toHaveText(TITLE);
  await expect(outcomes.getByTestId('outcome-type')).toHaveText('Driver');
  await expect(outcomes.getByTestId('kb-none')).toHaveAttribute('title', DRIVER);

  await row.getByRole('checkbox', { name: `Select ${TITLE}` }).check();
  await page.getByRole('tabpanel').first().getByRole('button', { name: 'Install selected (1)' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText(TITLE);
  await expect(dialog).not.toContainText(DRIVER);
  await dialog.getByRole('button', { name: 'Install selected (1)' }).click();
  const toast = page.locator('[data-sonner-toast]').filter({ hasText: 'Updates installed' });
  await expect(toast).toContainText(`1 update installed: ${TITLE} - no reboot needed`, { timeout: 20_000 });

  await page.goto(`/jobs/${jobId}`, { waitUntil: 'domcontentloaded' });
  await page.locator('tbody tr', { has: page.getByRole('link', { name: hostname }) }).click();
  await expect(page.getByTestId('patch-output')).toContainText(`1 update installed: ${TITLE} - no reboot needed`);
});

test('Updates tab: installed updates show their package state; a later failed attempt is a note, not "Failed"', async ({ page, request }) => {
  // seen 2026-12-11: a cumulative update installed and running, the history's newest entry a cancelled download of
  // Windows' own client - the list said "Failed"
  const hostname = `e2e-win-pkgstate-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers, data: { hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows 11 Pro' } } },
  })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/inventory/hotfixes`, { headers, data: {
    hostname, nodeId: hostname,
    hotfixes: [{ hotfixId: 'KB9940001', description: 'Security Update', installedOn: '2026-12-10', kind: 'cumulative', state: 'installed' },
               { hotfixId: 'KB9940002', description: 'Update', installedOn: '2026-12-10', state: 'installPending' },
               { hotfixId: 'KB9940003', description: 'Update', installedOn: '2026-12-10' }],
    updateHistory: [
      { updateId: 'cu', kbId: 'KB9940001', title: '2026-12 Cumulative Update (KB9940001)', installedOn: '2026-12-10T23:21:50Z',
        operation: 'Installation', resultCode: 'Failed' },
      { updateId: 'net', kbId: 'KB9940002', title: '2026-12 .NET Update (KB9940002)', installedOn: '2026-12-10T23:20:00Z',
        operation: 'Installation', resultCode: 'Succeeded' },
      { updateId: 'old', kbId: 'KB9940003', title: '2026-12 Update (KB9940003)', installedOn: '2026-12-10T23:19:00Z',
        operation: 'Installation', resultCode: 'Failed' },
    ],
  } })).ok()).toBeTruthy();
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const panel = page.getByRole('tabpanel').first();
  const cu = panel.locator('tr', { hasText: 'KB9940001' }).first();
  await expect(cu.getByTestId('hotfix-later-failed')).toHaveText(/^Installed\s*\(history: Failed\)$/);
  await expect(cu.locator('.text-red-500')).toHaveCount(0);
  await expect(panel.locator('tr', { hasText: 'KB9940002' }).first().getByTestId('hotfix-package-state')).toHaveText('Waiting for restart');
  // an older agent (no state): Windows lists it, so installed as well
  await expect(panel.locator('tr', { hasText: 'KB9940003' }).first().getByTestId('hotfix-later-failed')).toHaveText(/^Installed\s*\(history: Failed\)$/);
});

test('Updates tab: SQL Server updates from the installed programs, as Windows and DISM do not list them', async ({ page, request }) => {
  const hostname = `e2e-win-product-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers, data: { hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' } } },
  })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/inventory/software`, { headers, data: { hostname, nodeId: hostname, programs: [
    { name: 'Hotfix 3570 for SQL Server 2017 (KB9960002) (64-bit)', version: '14.0.3570.2', installDate: '20261114' },
    { name: 'Hotfix 3560 for SQL Server 2017 (KB9960001) (64-bit)', version: '14.0.3560.2', installDate: '20261016' },
    { name: 'Microsoft Report Viewer Redistributable 2008 (KB9960004)', version: '9.0.30731' },
  ] } })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/inventory/hotfixes`, { headers, data: { hostname, nodeId: hostname,
    hotfixes: [{ hotfixId: 'KB9960010', description: 'Security Update', installedOn: '2026-12-10' }], updateHistory: [] } })).ok()).toBeTruthy();
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const products = page.getByTestId('product-updates');
  await expect(products).toContainText('Product updates (2)');
  await expect(products.locator('tbody tr').first()).toContainText('KB9960002');
  await expect(products.locator('tbody tr').first()).toContainText('14.0.3570.2');
  await expect(products.locator('tbody tr').first()).toContainText('Installed');
  await expect(products).not.toContainText('Report Viewer');
});

test('Updates tab: installed updates with their history title, repeated Store updates as one row', async ({ page, request }) => {
  const hostname = `e2e-win-history-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers, data: { hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows 11 Pro' } } },
  })).ok()).toBeTruthy();
  const store = Array.from({ length: 8 }, (_, i) => ({
    updateId: `store-${i}`, title: '9NBLGGH4R32N-Microsoft.WindowsAppRuntime.2', installedOn: `2026-11-20T0${i}:10:00Z`,
    operation: 'Installation', resultCode: 'Succeeded',
  }));
  expect((await request.post(`${API_URL}/api/v1/inventory/hotfixes`, { headers, data: {
    hostname, nodeId: hostname,
    hotfixes: [{ hotfixId: 'KB5132061', description: 'Security Update', installedOn: '2026-11-12' },
               { hotfixId: 'KB5132688', description: 'Security Update', installedOn: '2026-11-12' },
               { hotfixId: 'KB5054156', description: 'Update', installedOn: '2025-11-30', kind: 'enablement',
                 title: 'Feature Update for Windows 11 25H2 via Enablement Package (KB5054156)' },
               { hotfixId: 'KB5132689', description: 'Security Update', installedOn: '2026-11-12', kind: 'servicingStack',
                 title: 'Servicing Stack 10.0.26100.9971' }],
    updateHistory: [
      { updateId: 'cu', kbId: 'KB5132061', title: '2026-11 Cumulative Update for Windows 11 Version 25H2 for x64-based Systems (KB5132061)',
        installedOn: '2026-11-12T03:10:00Z', operation: 'Installation', resultCode: 'Succeeded' },
      ...store,
      // drivers have no KB and no classification in the history: typed by their title
      { updateId: 'drv-1', title: 'Microsoft - HIDClass - 10/27/2015 12:00:00 AM - 9.9.108.0', installedOn: '2026-10-23T03:10:00Z',
        operation: 'Installation', resultCode: 'Succeeded' },
      { updateId: 'drv-2', title: 'Lenovo System Driver Update (26.9.0.9)', installedOn: '2026-10-23T03:11:00Z',
        operation: 'Installation', resultCode: 'Succeeded' },
      // more than the 50 rows shown at first
      ...Array.from({ length: 60 }, (_, i) => ({
        updateId: `edge-${i}`, title: `Microsoft Edge-Stable Channel Version 1${String(i).padStart(2, '0')} Update for x64 based Editions`,
        installedOn: new Date(Date.UTC(2026, 8, 1) + i * 3600_000).toISOString(), operation: 'Installation', resultCode: 'Succeeded',
      })),
    ],
  } })).ok()).toBeTruthy();
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const panel = page.getByRole('tabpanel').first();
  const cu = panel.locator('tr', { hasText: 'KB5132061' }).first();
  await expect(cu).toContainText('2026-11 Cumulative Update for Windows 11');
  // no history entry: the description, muted, with the reason in the hover text
  const ssu = panel.locator('tr', { hasText: 'KB5132688' });
  await expect(ssu.getByRole('cell', { name: 'Security Update' }).first()).toHaveAttribute('title', /no entry for it/);
  // ...with its search in the Microsoft Update Catalog (finds servicing stack updates too)
  await expect(ssu.getByRole('link', { name: 'Update Catalog' })).toHaveAttribute('href', 'https://www.catalog.update.microsoft.com/Search.aspx?q=KB5132688');
  // a KB whose servicing package the agent read: its name and kind
  const ekb = panel.locator('tr', { hasText: 'KB5054156' });
  await expect(ekb).toContainText('Feature Update for Windows 11 25H2 via Enablement Package (KB5054156)');
  await expect(ekb.locator('td').nth(3)).toHaveText('Enablement package');
  const ssu2 = panel.locator('tr', { hasText: 'KB5132689' });
  await expect(ssu2).toContainText('Servicing Stack 10.0.26100.9971');
  await expect(ssu2.locator('td').nth(3)).toHaveText('Servicing stack');
  // the history is its own view (?updates=history), searchable
  await expect(panel.locator('tr', { hasText: 'Microsoft.WindowsAppRuntime.2' })).toHaveCount(0);
  await page.getByRole('tab', { name: /^History/ }).click();
  await expect(page).toHaveURL(/[?&]updates=history/);
  const rows = panel.locator('tr', { hasText: 'Microsoft.WindowsAppRuntime.2' });
  await expect(rows).toHaveCount(1);
  await expect(rows).toContainText('8x');
  // drivers in the history: type Driver, like in the list of available updates
  for (const title of ['Microsoft - HIDClass', 'Lenovo System Driver Update']) {
    await expect(panel.locator('tr', { hasText: title }).locator('td').nth(3)).toHaveText('Driver');
  }
  await expect(panel.locator('tr', { hasText: 'Version 159 Update' }).first().locator('td').nth(3)).toHaveText('Update');
  // the newest 50 rows, all on request
  const edge = panel.locator('tr', { hasText: 'Microsoft Edge-Stable Channel' });
  await expect(edge).toHaveCount(46);
  await panel.getByRole('button', { name: /Show all \(/ }).click();
  await expect(edge).toHaveCount(60);
  await panel.getByRole('button', { name: 'Show fewer' }).click();
  await expect(edge).toHaveCount(46);
  // search by type (the shown label), by KB, and nothing found
  const search = panel.getByRole('searchbox', { name: /Search the history/ });
  await search.fill('driver');
  await expect(panel.locator('tbody tr')).toHaveCount(2);
  await search.fill('kb5132061');
  await expect(panel.locator('tbody tr')).toHaveCount(1);
  await search.fill('no-such-update');
  await expect(panel.getByText('No history entry matches the search.')).toBeVisible();
  // a link opens the view; another node tab leaves no ?updates= behind
  await page.goto(`/nodes/${hostname}?tab=updates&updates=history`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('tab', { name: /^History/ })).toHaveAttribute('aria-selected', 'true');
  await page.getByRole('tab', { name: 'Security' }).click();
  await expect(page).not.toHaveURL(/updates=/);
});

test('Updates tab: "Reboot when the installation is done" - the popup says the restart as a clock time', async ({ page, request }) => {
  const hostname = `e2e-win-restart-${Date.now()}`;
  await windowsNode(request, hostname);
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  // the server answers the job; the agent's result: one update installed, a reboot needed
  await page.route('**/api/v1/jobs', async (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    await route.fulfill({ json: { id: '00000000-0000-4000-8000-0000000000cc' } });
  });
  const stdout = `${header}\n${JSON.stringify({ installed: [CU], failed: [], reboot_required: true, error: null, note: null,
    outcomes: { [CU]: { outcome: 'installed', replaced_by: null, date: null } }, details: {} })}\n`;
  await page.route('**/api/v1/jobs/00000000-0000-4000-8000-0000000000cc', (route) =>
    route.fulfill({ json: { instances: [{ status: 'success', stdout, stderr: '' }] } }));
  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('tabpanel').first().getByRole('button', { name: /^Install updates/ }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByText('Reboot when the installation is done (one minute later)').click();
  await dialog.getByRole('button', { name: /^Install updates/ }).click();
  const toast = page.locator('[data-sonner-toast]').filter({ hasText: 'Updates installed' });
  // a clock time a minute from now, never "in one minute"
  await expect(toast).toContainText(/restarting at \d{2}:\d{2}( [AP]M)? \(one minute after the installation\)/, { timeout: 20_000 });
  await expect(toast).not.toContainText('in one minute');
});
