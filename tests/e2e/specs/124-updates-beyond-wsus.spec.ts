import { test, expect, type APIRequestContext } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Updates beyond WSUS on a Windows node's Updates tab: "Also search Microsoft Update (ignores WSUS)" next to the
// search (WSUS nodes only, off), the comparison's updates in one collapsed block below the list (absent without
// a comparison), the list's header "via WSUS (approved updates only)", "behind Microsoft" in the search line
// from MSRC rows the test imports (made-up documents 1997-Nov / 1997-Dec for Windows 11 26H2, very low
// revisions), and "WSUS offers none; drivers come from Microsoft Update" in the driver line. Round 2: "Ignore
// the Windows Update policy (this search only)" on a node with "Turn off access to all Windows Update features", and
// "<month> data - <current> not loaded yet" while the current Patch Tuesday month is not stored (CI: MSRC_SYNC=off,
// so the newest stored month is always older than today's). Round 3: "Install from Microsoft Update" - ticked rows
// of the block, the install dialog's line, the job's source and update IDs; an agent that does not report `mu_install` shows
// it disabled ("needs a newer agent"). Round 6: one "Install selected" for both lists - its count, the dialog's two
// groups and one reboot choice, one job with the Microsoft Update part; one list alone keeps its job; an agent
// without `combined_install` cannot mix. Round 7: the agent's reported list decides, not its version number.
// Names, KBs and IDs are invented.
const PRODUCT = '21946'; // MSRC: Windows 11 Version 26H2 for x64-based Systems (build 26300)
const WSUS = 'https://wsus.example.com:8531';
const update = (kb: string, title: string, n: number, extra = {}) => ({
  kb_id: kb, title, category: 'security', severity: 'Important', update_id: `e2eb0${n}00-0000-4000-8000-000000000001`, ...extra,
});
const CU_NOV = update('KB9970011', '1997-11 Cumulative Update for Windows 11 Version 26H2 (KB9970011)', 1);
const CU_DEC = update('KB9970012', '1997-12 Cumulative Update for Windows 11 Version 26H2 (KB9970012)', 2, { release_date: '1997-12-09', severity: 'Critical' });
const NET = update('KB9970013', '.NET Framework 4.8.1 update (KB9970013)', 3, { release_date: '1997-12-09' });

const msrcDocument = (id: string, released: string, kb: string | null, revision: number) => ({
  DocumentTitle: { Value: `${id} Security Updates` },
  DocumentTracking: { Identification: { ID: { Value: id } }, InitialReleaseDate: released, CurrentReleaseDate: released },
  Vulnerability: kb ? [{
    CVE: `CVE-1997-99${revision}`, Title: { Value: 'Test vulnerability' },
    ProductStatuses: [{ ProductID: [PRODUCT], Type: 3 }],
    Threats: [{ Type: 3, Description: { Value: 'Important' }, ProductID: [PRODUCT] }],
    CVSSScoreSets: [{ BaseScore: 7.8, ProductID: [PRODUCT] }],
    Remediations: [{ Description: { Value: kb }, ProductID: [PRODUCT], Type: 2, SubType: 'Security Update', FixedBuild: `10.0.26300.${revision}` }],
    RevisionHistory: [{ Number: '1.0', Date: released }],
  }] : [],
});

async function headers() {
  return { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
}

async function msrc(request: APIRequestContext, withFixes: boolean) {
  const h = await headers();
  for (const [id, released, kb, revision] of [['1997-Nov', '1997-11-11T08:00:00Z', '9970011', 100], ['1997-Dec', '1997-12-09T08:00:00Z', '9970012', 200]] as const) {
    const r = await request.post(`${API_URL}/api/v1/vulnerabilities/msrc/documents`, { headers: h, data: msrcDocument(id, released, withFixes ? kb : null, revision) });
    expect(r.ok(), await r.text()).toBeTruthy();
  }
}

const POLICY = { drivers_excluded: false, drivers_excluded_by: [], online_blocked: false, blocked: false };
// What the agent reports it can do (os.agentCapabilities): the page and the server go by it, not by the version
const MU = ['mu_install'];
const BOTH = ['mu_install', 'combined_install'];

async function systemReport(request: APIRequestContext, name: string, build: string, agent: string, caps?: string[]) {
  expect((await request.post(`${API_URL}/api/v1/inventory/system`, { headers: await headers(), data: {
    hostname: name, nodeId: name, os: { name: 'Microsoft Windows 11 Pro', version: '10.0', build, agentVersion: agent,
      ...(caps ? { agentCapabilities: caps } : {}) } } })).ok()).toBeTruthy();
}

async function windowsNode(request: APIRequestContext, name: string, build: string, source: 'wsus' | 'windows_update', comparison?: object,
  scan: object = { status: 'succeeded', policy: POLICY }, agent?: string, caps?: string[]) {
  const h = await headers();
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers: h, data: {
    hostname: name, nodeId: name, system: { os: { name: 'Microsoft Windows 11 Pro', version: '10.0', build } } } })).ok()).toBeTruthy();
  // by default an agent that searches Microsoft Update (it reports mu_install); `agent` without `caps`: an older one
  if (agent) await systemReport(request, name, build, agent, caps);
  else await systemReport(request, name, build, '0.10.1', MU);
  const r = await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers: h, data: {
    node_id: name, patches: [CU_NOV],
    scan: { source, server: source === 'wsus' ? WSUS : null, ...scan },
    ...(comparison ? { comparison } : {}),
  } });
  expect(r.ok(), await r.text()).toBeTruthy();
}

test.beforeAll(async ({ request }) => { await msrc(request, true); });
test.afterAll(async ({ request }) => { await msrc(request, false); });
test.beforeEach(async ({ page }) => { await page.addInitScript(() => localStorage.setItem('locale', 'en')); });

test('WSUS node with a comparison: tick box off, collapsed block below the list, status line facts, driver note', async ({ page, request }) => {
  const name = `e2e-beyond-${Date.now()}`;
  await windowsNode(request, name, '26300.150', 'wsus', { status: 'succeeded', duration_seconds: 61.2, updates: [CU_DEC, CU_NOV, NET] });
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });

  // the tick box: shown on a WSUS Windows node, off by default
  const compare = page.getByTestId('search-compare-mu');
  await expect(compare).toContainText('Also search Microsoft Update (ignores WSUS)');
  await expect(compare.getByRole('checkbox')).not.toBeChecked();

  // the status line: what the list is, and behind Microsoft (the KB on hover)
  const status = page.getByTestId('patch-scan-status');
  await expect(status.getByTestId('patch-scan-source')).toHaveText('via WSUS (approved updates only)');
  await expect(status.getByTestId('patch-scan-source')).not.toHaveClass(/text-amber-500/);
  await expect(status.getByTestId('patch-scan-source')).toHaveAttribute('title', new RegExp(`WSUS server: ${WSUS.replace(/[.:/]/g, '\\$&')}`));
  const behind = status.getByTestId('behind-microsoft');
  await expect(behind).toHaveText('Microsoft: Dec 1997 (1 month behind)');
  await expect(behind).toHaveAttribute('title', /KB9970012 \(Dec 1997, build 10\.0\.26300\.200\) - this node: build 10\.0\.26300\.150/);

  // the list is unchanged: only what WSUS offered
  const list = page.getByTestId('available-updates');
  await expect(list.locator('table').first().locator('tbody tr')).toHaveCount(1);
  await expect(list.locator('table').first()).toContainText('KB9970011');

  // the comparison: one block below the list, closed; only what WSUS did not offer, no checkboxes
  const block = list.getByTestId('not-offered-by-wsus');
  await expect(block).toBeVisible();
  expect(await block.getAttribute('open')).toBeNull();
  await expect(block.locator('summary')).toContainText(/Not offered by WSUS \(2\) - from a Microsoft Update search on \d/);
  await expect(block.locator('table')).toBeHidden();
  await block.locator('summary').getByText(/^Not offered by WSUS/).click();
  await expect(block.locator('tbody tr')).toHaveCount(2);
  await expect(block.locator('tbody tr').first()).toContainText('KB9970012');
  await expect(block.locator('tbody tr').first()).toContainText('critical');
  await expect(block).not.toContainText('KB9970011');
  // the agent does not say its version here: picking is offered, but disabled with the version it needs
  await expect(block.getByRole('checkbox')).toHaveCount(3);
  await expect(block.getByTestId('install-from-mu')).toHaveCount(0);  // round 6: the list's "Install selected" installs them
  await expect(block).toContainText('install them from Microsoft Update on this node only');

  // drivers included, the WSUS search found none: the driver line says where drivers come from (how, on hover)
  await expect(list.getByTestId('driver-setting-effective')).toHaveText('Included - default - WSUS offers none; drivers come from Microsoft Update');
  await expect(list.getByTestId('driver-setting-wsus-none')).toHaveAttribute('title', /"Also search Microsoft Update" with "Include drivers this time"/);
  // and the search offers drivers for the Microsoft Update search (drivers are not excluded here)
  await expect(page.getByTestId('search-with-drivers')).toContainText('Include drivers this time');
  await expect(page.getByTestId('search-with-drivers')).toHaveAttribute('title', /With "Also search Microsoft Update" it searches drivers there too/);
});

test('no comparison: no block; up to date with old data: not loaded yet; Windows Update node: no tick box, no driver note', async ({ page, request }) => {
  const wsus = `e2e-beyond-n-${Date.now()}`;
  await windowsNode(request, wsus, '26300.200', 'wsus');
  await page.goto(`/nodes/${wsus}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const list = page.getByTestId('available-updates');
  await expect(list.locator('tbody tr')).toHaveCount(1);
  await expect(list.getByTestId('not-offered-by-wsus')).toHaveCount(0);
  await expect(list.getByTestId('not-offered-by-wsus-failed')).toHaveCount(0);
  // up to date with the stored data, but the current Patch Tuesday month is not stored: not "up to date", not green
  const behind = page.getByTestId('behind-microsoft');
  await expect(behind).toHaveText(/^Microsoft: [A-Z][a-z]{2} \d{4} data - [A-Z][a-z]{2} \d{4} not loaded yet$/);
  await expect(behind).not.toContainText('up to date');
  await expect(behind).toHaveAttribute('data-not-loaded', 'true');
  await expect(behind).toHaveClass(/text-muted-foreground/);
  await expect(behind).toHaveAttribute('title', /not in the server's data yet .* Against the [A-Z][a-z]{2} \d{4} data this node is up to date/);
  await expect(page.getByTestId('search-compare-mu')).toBeVisible();

  const wu = `e2e-beyond-wu-${Date.now()}`;
  await windowsNode(request, wu, '26300.150', 'windows_update');
  await page.goto(`/nodes/${wu}?tab=updates`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('patch-scan-source')).toHaveText('via Windows Update');
  await expect(page.getByTestId('available-updates').locator('tbody tr')).toHaveCount(1);
  await expect(page.getByTestId('search-compare-mu')).toHaveCount(0);
  await expect(page.getByTestId('driver-setting-wsus-none')).toHaveCount(0);
});

test('a failed comparison is one line with its reason; the list stays', async ({ page, request }) => {
  const name = `e2e-beyond-f-${Date.now()}`;
  await windowsNode(request, name, '26300.150', 'wsus', { status: 'failed', reason: 'no_connection', error: '0x8024402C: The server name could not be resolved' });
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const list = page.getByTestId('available-updates');
  await expect(list.getByTestId('not-offered-by-wsus-failed')).toContainText('failed: no connection to Microsoft Update');
  await expect(list.getByTestId('not-offered-by-wsus-failed')).toHaveAttribute('title', /0x8024402C/);
  await expect(list.getByTestId('not-offered-by-wsus')).toHaveCount(0);
  await expect(list.locator('tbody tr')).toHaveCount(1);
});

// Q4 (crun round 10): reasons from Microsoft's tables - an HTTP status is the server's error, never "no connection";
// an unknown code is named with its code
for (const [reason, error, text] of [
  ['server_error', '0x80244022: Same as HTTP status 503', 'failed: Microsoft Update answered with an HTTP error (0x80244022)'],
  ['error', '0x8024A10A: not on the error page', 'failed: Windows Update reported an error (0x8024A10A)'],
] as const) {
  test(`a failed comparison names its reason from the code: ${reason}`, async ({ page, request }) => {
    const name = `e2e-beyond-${reason.slice(0, 3)}-${Date.now()}`;
    await windowsNode(request, name, '26300.150', 'wsus', { status: 'failed', reason, error });
    await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('available-updates').getByTestId('not-offered-by-wsus-failed')).toContainText(text);
  });
}

test('a comparison refused while the previous one still runs in the background says so; the list stays', async ({ page, request }) => {
  const name = `e2e-beyond-r-${Date.now()}`;
  await windowsNode(request, name, '26300.150', 'wsus', { status: 'failed', reason: 'previous_still_running',
    error: 'The previous Microsoft Update search is still running in the background (it did not finish within its time limit); try again later' });
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const list = page.getByTestId('available-updates');
  await expect(list.getByTestId('not-offered-by-wsus-failed')).toContainText(
    'failed: the previous Microsoft Update search is still running in the background (it did not finish within its time limit); try again later');
  await expect(list.locator('tbody tr')).toHaveCount(1);
});

test('blocked by the access policy without WSUS: "Ignore the Windows Update policy" ticked by default, drivers usable, the job carries the flag', async ({ page, request }) => {
  const name = `e2e-beyond-p-${Date.now()}`;
  // no WSUS, "Turn off access to all Windows Update features": the agent did not search
  await windowsNode(request, name, '26300.150', 'windows_update', undefined, { status: 'failed',
    error: 'Blocked by policy: "Turn off access to all Windows Update features" is enabled and no WSUS server is configured',
    policy: { ...POLICY, online_blocked: true, blocked: true } });
  // No agent answers in the test: the job's state comes back as finished
  await page.route(/\/api\/v1\/jobs\/[0-9a-f-]{36}$/, (route) => route.request().method() === 'GET'
    ? route.fulfill({ json: { instances: [{ status: 'success', stdout: 'Patch scan completed and results submitted.' }] } })
    : route.continue());
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });

  // the option in place of the (hidden) Microsoft Update option; what the policy is on hover
  const anyway = page.getByTestId('search-ignore-policy');
  await expect(anyway).toHaveText('Ignore the Windows Update policy (this search or installation)', { timeout: 15_000 });  // the page's first load
  await expect(anyway).toHaveAttribute('title', /The policy "Turn off access to all Windows Update features" is set on this node\. It blocks .* Windows still allows searches and installations .* Without WSUS it is ticked by default.* Nothing on the node is changed/);
  // without WSUS the policy blocks everything: a search started here by hand is meant (user 2026-12-11)
  await expect(anyway.getByRole('checkbox')).toBeChecked();
  await expect(page.getByTestId('search-compare-mu')).toHaveCount(0);
  const drivers = page.getByTestId('search-with-drivers').getByRole('checkbox');
  await expect(drivers).toBeEnabled();
  // unticked: as before, drivers cannot be searched past the policy
  await anyway.getByRole('checkbox').click();
  await expect(drivers).toBeDisabled();
  await expect(page.getByTestId('search-with-drivers')).toHaveAttribute('title', /tick "Ignore the Windows Update policy"/);
  await anyway.getByRole('checkbox').click();
  await expect(drivers).toBeEnabled();
  await drivers.click();
  const created = page.waitForRequest((r) => r.url().endsWith('/api/v1/jobs') && r.method() === 'POST');
  const answer = page.waitForResponse((r) => r.url().endsWith('/api/v1/jobs') && r.request().method() === 'POST');
  await page.getByRole('button', { name: /Search for updates/ }).click();
  const job = (await created).postDataJSON();
  expect(job.commandType).toBe('patch_scan');
  expect(job.commandData).toMatchObject({ ignore_access_policy: true, include_drivers: true });
  expect(job.name).toContain('despite the Windows Update policy');
  const response = await answer;
  expect(response.ok(), await response.text()).toBeTruthy();
  // one search only: the drivers option unticked again once it finished, the policy box back to its default
  await expect(drivers).not.toBeChecked({ timeout: 20_000 });
  await expect(anyway.getByRole('checkbox')).toBeChecked();
  await request.delete(`${API_URL}/api/v1/jobs/${(await response.json()).id}`, { headers: await headers() });
});

test('WSUS node pinned by the access policy: Microsoft Update only with "Ignore the Windows Update policy"; a search past it says so', async ({ page, request }) => {
  const name = `e2e-beyond-pw-${Date.now()}`;
  await windowsNode(request, name, '26300.150', 'wsus', undefined, { status: 'succeeded', policy: { ...POLICY, online_blocked: true } });
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const compare = page.getByTestId('search-compare-mu');
  await expect(compare.getByRole('checkbox')).toBeDisabled();
  await expect(compare).toHaveAttribute('title', /tick "Ignore the Windows Update policy"/);
  await expect(page.getByTestId('search-with-drivers').getByRole('checkbox')).toBeEnabled();  // WSUS still searches
  await page.getByTestId('search-ignore-policy').getByRole('checkbox').click();
  await expect(compare.getByRole('checkbox')).toBeEnabled();
  await expect(page.getByTestId('patch-scan-policy-overridden')).toHaveCount(0);

  // the agent searched despite the policy: the status line says so
  await windowsNode(request, name, '26300.150', 'wsus', undefined, { status: 'succeeded',
    policy: { ...POLICY, policy_overridden: true } });
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('patch-scan-policy-overridden')).toHaveText('- searched despite the Windows Update policy');
  await expect(page.getByTestId('patch-scan-status')).toContainText(/Succeeded\s*- searched despite the Windows Update policy/);
  // the policy is still set: the option stays
  await expect(page.getByTestId('search-ignore-policy')).toBeVisible();
});

test('an installation despite the access policy: the list\'s updates install with the flag; an older agent keeps respecting it', async ({ page, request }) => {
  // seen 2026-12-11: updates found by a search that ignored the policy failed to install ("Blocked by policy")
  const name = `e2e-beyond-pi-${Date.now()}`;
  const overridden = { status: 'succeeded', policy: { ...POLICY, online_blocked: true, policy_overridden: true } };
  await windowsNode(request, name, '26300.150', 'windows_update', undefined, overridden, '0.10.1', [...MU, 'install_ignore_policy']);
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('search-ignore-policy').getByRole('checkbox')).toBeChecked();
  await page.getByTestId('install-updates').click();
  const { job } = await confirmInstall(page, request);
  expect(job.commandType).toBe('patch_install');
  expect(job.commandData).toMatchObject({ kb_ids: ['KB9970011'], ignore_access_policy: true });
  expect(job.name).toContain('despite the Windows Update policy');

  // an agent that honors it only for searches: the installation goes without it (the server would refuse it)
  await windowsNode(request, name, '26300.150', 'windows_update', undefined, overridden, '0.10.1', MU);
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.getByTestId('install-updates').click();
  const older = (await confirmInstall(page, request)).job;
  expect(older.commandData.ignore_access_policy).toBeUndefined();
});

// --- "Install from Microsoft Update" ---------------------------------------------------------------------------

test('Install from Microsoft Update: two ticked rows, the dialog line, the job carries the source and the update IDs', async ({ page, request }) => {
  const name = `e2e-beyond-mi-${Date.now()}`;
  await windowsNode(request, name, '26300.150', 'wsus', { status: 'succeeded', updates: [CU_DEC, CU_NOV, NET] }, undefined, '0.9.69', MU);
  // No agent answers in the test: the job's state comes back as finished
  await page.route(/\/api\/v1\/jobs\/[0-9a-f-]{36}$/, (route) => route.request().method() === 'GET'
    ? route.fulfill({ json: { instances: [{ status: 'success', stdout: '{"installed":["KB9970012","KB9970013"],"failed":[],"source":"microsoft_update"}' }] } })
    : route.continue());
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const block = page.getByTestId('not-offered-by-wsus');
  await block.locator('summary').getByText(/^Not offered by WSUS/).click();
  // one install button for both lists: the list's (round 6)
  const button = page.getByTestId('install-updates');
  await expect(block.getByTestId('install-from-mu')).toHaveCount(0);
  await expect(button).toHaveText('Install updates');
  await expect(block.getByTestId('mu-install-needs-agent')).toHaveCount(0);

  // tick two rows: the button counts them, the block's title says they are ticked
  await block.getByRole('checkbox', { name: 'Select KB9970012' }).check();
  await block.getByRole('checkbox', { name: 'Select KB9970013' }).check();
  await expect(button).toBeEnabled();
  await expect(button).toHaveText('Install selected (2)');
  await expect(block.getByTestId('mu-ticked')).toHaveText('2 ticked - "Install selected" installs them');
  await expect(block.getByTestId('mu-select-all')).toBeChecked();
  await button.click();

  // the existing install dialog, with one line about where they come from (more on hover)
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('KB9970012, KB9970013');
  const note = dialog.getByTestId('mu-install-note');
  await expect(note).toHaveText('Not approved in WSUS: installed directly from Microsoft Update on this node only.');
  await expect(note).toHaveAttribute('title', /installs exactly the ticked updates, by their update ID\. The node's WSUS configuration is not changed/);

  const created = page.waitForRequest((r) => r.url().endsWith('/api/v1/jobs') && r.method() === 'POST');
  const answer = page.waitForResponse((r) => r.url().endsWith('/api/v1/jobs') && r.request().method() === 'POST');
  // not approved in the catalog: the admin approves them for this node, as for any installation
  await dialog.getByRole('button', { name: 'Approve for this node and install' }).click();
  const job = (await created).postDataJSON();
  expect(job.commandType).toBe('patch_install');
  expect(job.commandData).toMatchObject({
    source: 'microsoft_update', kb_ids: ['KB9970012', 'KB9970013'],
    update_ids: { KB9970012: CU_DEC.update_id, KB9970013: NET.update_id },
  });
  expect(job.commandData.search_first).toBeUndefined();
  expect(job.name).toBe('Install from Microsoft Update: KB9970012, KB9970013');
  const response = await answer;
  expect(response.ok(), await response.text()).toBeTruthy();
  const id = (await response.json()).id;
  // the server stored what the agent gets, with the job's text
  const stored = await (await request.get(`${API_URL}/api/v1/jobs/${id}`, { headers: await headers() })).json();
  const data = typeof (stored.commandData ?? stored.command_data) === 'string' ? JSON.parse(stored.commandData ?? stored.command_data) : (stored.commandData ?? stored.command_data);
  expect(data).toMatchObject({ source: 'microsoft_update', update_ids: { KB9970012: CU_DEC.update_id, KB9970013: NET.update_id } });
  expect(stored.description).toMatch(/^Installed from Microsoft Update \(not approved in WSUS\): KB9970012, KB9970013/);
  await request.delete(`${API_URL}/api/v1/jobs/${id}`, { headers: await headers() });
});

test('Install from Microsoft Update after "Ignore the Windows Update policy": the dialog line says the policy is ignored too', async ({ page, request }) => {
  const name = `e2e-beyond-ma-${Date.now()}`;
  await windowsNode(request, name, '26300.150', 'wsus', { status: 'succeeded', updates: [CU_DEC] },
    { status: 'succeeded', policy: { ...POLICY, policy_overridden: true } }, '0.9.69', MU);
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const block = page.getByTestId('not-offered-by-wsus');
  await block.locator('summary').getByText(/^Not offered by WSUS/).click();
  await block.getByRole('checkbox', { name: 'Select KB9970012' }).check();
  await page.getByTestId('install-updates').click();
  const note = page.getByRole('dialog').getByTestId('mu-install-note');
  await expect(note).toHaveText('Not approved in WSUS: installed directly from Microsoft Update on this node only, despite the Windows Update policy (as the search they come from).');
  await expect(note).toHaveAttribute('title', /ignored the Windows Update policy, so this installation also ignores "Turn off access to all Windows Update features" - this time only/);
  // round 4: the first line says where the update comes from, not "with Windows Update"
  await expect(page.getByRole('dialog')).toContainText(/The agent installs 1 update from Microsoft Update: /);
  await expect(page.getByRole('dialog')).not.toContainText('with Windows Update');
  await page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('an agent that cannot search Microsoft Update: both search options disabled with the reason, the server refuses them', async ({ page, request }) => {
  const name = `e2e-beyond-old-${Date.now()}`;
  // the policy is set, so "Ignore the Windows Update policy" is offered too
  await windowsNode(request, name, '26300.150', 'wsus', undefined, { status: 'succeeded', policy: { ...POLICY, online_blocked: true } }, '0.10.0');
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const compare = page.getByTestId('search-compare-mu');
  await expect(compare.getByRole('checkbox')).toBeDisabled();
  await expect(compare).toHaveAttribute('title', /^Needs a newer agent: this node's agent cannot search Microsoft Update - it would search WSUS only\.$/);
  const anyway = page.getByTestId('search-ignore-policy');
  await expect(anyway.getByRole('checkbox')).toBeDisabled();
  await expect(anyway).toHaveAttribute('title', /^Needs a newer agent/);
  // the server: no silent "nothing found" from an agent that ignores the flag
  const nodeId = (await (await request.get(`${API_URL}/api/v1/nodes/${name}`, { headers: await headers() })).json()).id;
  for (const flag of ['compare_microsoft_update', 'ignore_access_policy']) {
    const r = await request.post(`${API_URL}/api/v1/jobs`, { headers: await headers(), data: {
      name: 'Search for updates', targetType: 'device', targetId: nodeId, commandType: 'patch_scan', commandData: { [flag]: true } } });
    expect(r.status()).toBe(400);
    expect((await r.json()).detail).toBe(`${flag}: this node's agent cannot search Microsoft Update (it would search WSUS only); it needs a newer agent`);
  }
});

test('Install from Microsoft Update with an older agent: disabled, "needs a newer agent"', async ({ page, request }) => {
  const name = `e2e-beyond-mo-${Date.now()}`;
  // a build that reports no list - whatever its number
  await windowsNode(request, name, '26300.150', 'wsus', { status: 'succeeded', updates: [CU_DEC, NET] }, undefined, '0.9.72');
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const block = page.getByTestId('not-offered-by-wsus');
  await expect(block.getByTestId('mu-install-needs-agent')).toHaveText('needs a newer agent');
  await expect(block.getByTestId('install-from-mu')).toHaveCount(0);
  await block.locator('summary').getByText(/^Not offered by WSUS/).click();
  const boxes = block.getByRole('checkbox');
  await expect(boxes).toHaveCount(3);
  for (const box of await boxes.all()) await expect(box).toBeDisabled();
  // nothing of the block can be counted: the list's button is as before
  await expect(page.getByTestId('install-updates')).toHaveText('Install updates');
});

// --- Round 6: one installation for both lists ------------------------------------------------------------------

/** A WSUS node whose list has CU_NOV and whose comparison has CU_DEC and NET, on agent `agent`; the page open, the
 *  block open, and the next job POST answered by the server (no agent answers: the job's state comes back finished) */
async function bothLists(page: import('@playwright/test').Page, request: APIRequestContext, agent: string, caps?: string[]) {
  const name = `e2e-beyond-both-${agent.replace(/\./g, '')}-${Date.now()}`;
  await windowsNode(request, name, '26300.150', 'wsus', { status: 'succeeded', updates: [CU_DEC, NET] }, undefined, agent, caps);
  await page.route(/\/api\/v1\/jobs\/[0-9a-f-]{36}$/, (route) => route.request().method() === 'GET'
    ? route.fulfill({ json: { instances: [{ status: 'success', stdout: '{"installed":[],"failed":[]}' }] } })
    : route.continue());
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const list = page.getByTestId('available-updates');
  const block = list.getByTestId('not-offered-by-wsus');
  await block.locator('summary').getByText(/^Not offered by WSUS/).click();
  return { name, list: list.locator('table').first(), block, button: page.getByTestId('install-updates') };
}

/** Confirms the open install dialog (approving for the node) and returns the job request and the server's answer */
async function confirmInstall(page: import('@playwright/test').Page, request: APIRequestContext) {
  const created = page.waitForRequest((r) => r.url().endsWith('/api/v1/jobs') && r.method() === 'POST');
  const answer = page.waitForResponse((r) => r.url().endsWith('/api/v1/jobs') && r.request().method() === 'POST');
  await page.getByRole('dialog').getByTestId('install-confirm').click();
  const job = (await created).postDataJSON();
  const response = await answer;
  expect(response.ok(), await response.text()).toBeTruthy();
  const id = (await response.json()).id;
  const stored = await (await request.get(`${API_URL}/api/v1/jobs/${id}`, { headers: await headers() })).json();
  await request.delete(`${API_URL}/api/v1/jobs/${id}`, { headers: await headers() });
  return { job, stored };
}

test('both lists ticked: one button with the sum, the dialog has both groups and one reboot choice, one job with both parts', async ({ page, request }) => {
  const { list, block, button } = await bothLists(page, request, '0.9.10', BOTH);
  await list.getByRole('checkbox', { name: 'Select KB9970011' }).check();
  await expect(button).toHaveText('Install selected (1)');
  await block.getByRole('checkbox', { name: 'Select KB9970012' }).check();
  await block.getByRole('checkbox', { name: 'Select KB9970013' }).check();
  await expect(button).toHaveText('Install selected (3)');
  await expect(page.getByTestId('install-both-needs-agent')).toHaveCount(0);
  await button.click();

  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('Install the selected updates?');
  await expect(dialog).toContainText('The agent installs 3 updates in one installation: first from WSUS, then from Microsoft Update.');
  await expect(dialog.getByTestId('install-group-wsus')).toContainText('From WSUS (1)');
  await expect(dialog.getByTestId('install-group-wsus')).toContainText('KB9970011');
  await expect(dialog.getByTestId('install-group-mu')).toContainText('From Microsoft Update - not approved in WSUS (2)');
  await expect(dialog.getByTestId('install-group-mu')).toContainText('KB9970012, KB9970013');
  await expect(dialog.getByTestId('mu-install-note')).toHaveText('Not approved in WSUS: installed directly from Microsoft Update on this node only.');
  // one reboot choice for all
  await expect(dialog.locator('fieldset')).toHaveCount(1);
  await expect(dialog.locator('input[type="radio"][name="reboot"]')).toHaveCount(3);
  await dialog.locator('input[type="radio"][value="force"]').check();

  const { job, stored } = await confirmInstall(page, request);
  expect(job.commandType).toBe('patch_install');
  expect(job.commandData).toMatchObject({
    kb_ids: ['KB9970011'], update_ids: { KB9970011: CU_NOV.update_id }, reboot_policy: 'force',
    microsoft_update: { kb_ids: ['KB9970012', 'KB9970013'], update_ids: { KB9970012: CU_DEC.update_id, KB9970013: NET.update_id } },
  });
  expect(job.commandData.source).toBeUndefined();
  expect(job.name).toBe('Install updates: KB9970011 (WSUS); KB9970012, KB9970013 (from Microsoft Update, not approved in WSUS)');
  expect(stored.description).toBe('From WSUS: KB9970011; installed from Microsoft Update (not approved in WSUS): KB9970012, KB9970013');
});

test('one list ticked keeps its job: only the list\'s updates, only the block\'s updates', async ({ page, request }) => {
  const { list, block, button } = await bothLists(page, request, '0.9.10', BOTH);
  await list.getByRole('checkbox', { name: 'Select KB9970011' }).check();
  await button.click();
  await expect(page.getByRole('dialog').getByTestId('install-groups')).toHaveCount(0);
  await expect(page.getByRole('dialog').getByTestId('mu-install-note')).toHaveCount(0);
  await expect(page.getByRole('dialog')).toContainText('with Windows Update: KB9970011');
  const wsus = (await confirmInstall(page, request)).job;
  expect(Object.keys(wsus.commandData).sort()).toEqual(['approveForNode', 'kb_ids', 'reboot_policy', 'timeout', 'update_ids']);
  expect(wsus.commandData.kb_ids).toEqual(['KB9970011']);

  await page.reload({ waitUntil: 'domcontentloaded' });
  await block.locator('summary').getByText(/^Not offered by WSUS/).click();
  await block.getByRole('checkbox', { name: 'Select KB9970012' }).check();
  await expect(button).toHaveText('Install selected (1)');
  await button.click();
  await expect(page.getByRole('dialog').getByTestId('install-groups')).toHaveCount(0);
  await expect(page.getByRole('dialog')).toContainText('The agent installs 1 update from Microsoft Update: ');
  const mu = (await confirmInstall(page, request)).job;
  expect(mu.commandData).toMatchObject({ source: 'microsoft_update', kb_ids: ['KB9970012'], update_ids: { KB9970012: CU_DEC.update_id } });
  expect(mu.commandData.microsoft_update).toBeUndefined();
  expect(mu.name).toBe('Install from Microsoft Update: KB9970012');
});

test('an agent without combined_install: each list alone, not both - disabled, "needs a newer agent"', async ({ page, request }) => {
  const { list, block, button } = await bothLists(page, request, '0.9.71', MU);
  await block.getByRole('checkbox', { name: 'Select KB9970012' }).check();
  await expect(button).toBeEnabled();
  await list.getByRole('checkbox', { name: 'Select KB9970011' }).check();
  await expect(button).toHaveText('Install selected (2)');
  await expect(button).toBeDisabled();
  await expect(page.getByTestId('install-both-needs-agent')).toHaveText('Both lists in one installation: needs a newer agent');
  await expect(button).toHaveAttribute('title', /in one job with a newer agent\. Untick one list/);
  // untick one list: allowed again
  await block.getByRole('checkbox', { name: 'Select KB9970012' }).uncheck();
  await expect(button).toBeEnabled();
  await expect(page.getByTestId('install-both-needs-agent')).toHaveCount(0);
  // the server refuses the combined job for it with the version
  const h = await headers();
  const r = await request.post(`${API_URL}/api/v1/jobs`, { headers: h, data: {
    name: 'x', targetType: 'device', targetId: page.url().split('/nodes/')[1].split('?')[0], commandType: 'patch_install',
    commandData: { kb_ids: ['KB9970011'], microsoft_update: { kb_ids: ['KB9970012'], update_ids: { KB9970012: CU_DEC.update_id } }, approveForNode: true } } });
  expect(r.status()).toBe(400);
  expect(await r.text()).toContain("needs a newer agent: this node's agent (0.9.71) does not report combined_install");
});

test('the agent\'s list decides, not its number: 0.9.72 without it cannot, the next report with it can', async ({ page, request }) => {
  const { name, list, block, button } = await bothLists(page, request, '0.9.72');
  await expect(block.getByTestId('mu-install-needs-agent')).toHaveText('needs a newer agent');
  for (const box of await block.getByRole('checkbox').all()) await expect(box).toBeDisabled();
  // the agent updates and reports its list with the next system report (a higher or a lower number alike)
  await systemReport(request, name, '26300.150', '0.9.10', BOTH);
  await page.reload({ waitUntil: 'domcontentloaded' });
  await block.locator('summary').getByText(/^Not offered by WSUS/).click();
  await expect(block.getByTestId('mu-install-needs-agent')).toHaveCount(0);
  await block.getByRole('checkbox', { name: 'Select KB9970012' }).check();
  await list.getByRole('checkbox', { name: 'Select KB9970011' }).check();
  await expect(button).toHaveText('Install selected (2)');
  await expect(button).toBeEnabled();
  await expect(page.getByTestId('install-both-needs-agent')).toHaveCount(0);
});

test('up to date by the monthly data, but Microsoft Update offers more (an out-of-band update): not "up to date"', async ({ page, request }) => {
  const name = `e2e-beyond-oob-${Date.now()}`;
  // the newest monthly build is installed; the comparison still finds an update WSUS does not offer
  await windowsNode(request, name, '26300.200', 'wsus', { status: 'succeeded', duration_seconds: 20.5, updates: [NET] });
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const behind = page.getByTestId('patch-scan-status').getByTestId('behind-microsoft');
  await expect(behind).toHaveText('Microsoft Update offers 1 update beyond WSUS');
  await expect(behind).toHaveAttribute('data-up-to-date', 'false');
  await expect(behind).not.toHaveClass(/text-muted-foreground/);
  // the driver line says where "Inherit" comes from: the group's and the fleet's setting, one click away
  const where = page.getByTestId('driver-setting-where');
  await expect(where.getByRole('link', { name: 'group page (Updates)' })).toHaveAttribute('href', '/groups');
  await expect(where.getByRole('link', { name: 'Fleet updates' })).toHaveAttribute('href', '/patches/updates');
});
