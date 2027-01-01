import { readFileSync } from 'node:fs';
import { chromium, test, expect, type Locator, type Page, type Route } from '@playwright/test';

// Settings -> Discovery, Settings -> Enrollment tokens and Fleet -> Discovered in the house style (docs/UI-STYLE.md):
// back link to Settings, sections with a heading, grey examples in the fields, empty states, and an account edit
// that keeps the stored password when the field stays empty. Every API answer is a fixture.

const user = { id: 'review-user', username: 'review', is_active: true, is_superuser: true, roles: ['admin'] };
const account = { id: '00000000-0000-0000-0000-0000000000a1', name: 'AD read account', kind: 'ad',
  username: 'svc-octofleet@example.com', scope: null };
const source = { id: '00000000-0000-0000-0000-0000000000b1', name: 'Example domain', domain: 'example.com', host: null,
  last_dc: 'dc02.example.com',
  base_dns: ['OU=Workstations,DC=example,DC=com'], enabled: true, running: false,
  credential_id: '00000000-0000-0000-0000-0000000000a1', ldap_filter: '(operatingSystem=Windows*)', search_scope: 'subtree',
  schedule_minutes: 60, stale_days: 90,
  last_result: { computers: 58, new: 3, removed: 1, full: true, dc: 'dc02.example.com', durationSeconds: 10.2 },
  last_run_at: '2026-12-15T08:00:00Z',
  last_skipped: [{ dc: 'dc03.example.com', reason: 'dc03.example.com:636 closed the TLS handshake - the server has no '
    + 'certificate for LDAPS (a domain controller needs one from a Domain Controller or Kerberos Authentication template '
    + 'of AD CS, or, without a CA, create a self-signed certificate on the DC and pin it under Trusted certificates)' }],
  last_error: 'dc01.example.com:636 closed the TLS handshake - the server has no certificate for LDAPS (a domain '
    + 'controller needs one from a Domain Controller or Kerberos Authentication template of AD CS, or, without a CA, '
    + 'create a self-signed certificate on the DC and pin it under Trusted certificates)' };
const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, json: body });
/** The bell's answer (GET /notices) with these entries, all unread */
const bellOf = (notices: { at: string }[]) => ({ active: false, unread: notices.length, until: notices[0]?.at ?? null, notices });
const alertNotice = (id: string, at: string, event: string, data: object = {}) => ({ id, kind: 'alert', state: 'alert', version: '1', at, read: false, shown: true,
  data: { event, message: null, nodeId: null, node: null, runId: null, clusterId: null, ...data } });

const ouiSnapshot = { enabled: true, envOff: false, source: 'snapshot', rows: 0, snapshotDate: '2026-12-16', syncedAt: null,
  lastRunAt: '2026-12-16T08:00:00Z', lastError: 'timeout reaching https://standards-oui.ieee.org', running: false };
const eolSynced = { enabled: true, envOff: false, source: 'synced', rows: 288, snapshotDate: '2026-12-16',
  syncedAt: '2026-12-16T08:30:00Z', lastRunAt: '2026-12-16T08:30:00Z', lastError: null, running: false };
const eolOverride = { product: 'ubuntu', release: '16.04', eolFrom: '2021-04-02', eoesFrom: '2028-04-30', note: 'Example contract' };
const fingerprintSettings = { enabled: false, ports: [{ port: 443, proto: 'tcp' }, { port: 623, proto: 'udp' }], rate: 50, http: true,
  tls: true, snmp: { configured: true, version: '2c' }, defaultPorts: [{ port: 9100, proto: 'tcp' }] };
let fingerprintSaved: Record<string, unknown> | null = null;
let patched: Record<string, unknown> | null = null;
let posted: Record<string, unknown> | null = null;
let sourcePatched: Record<string, unknown> | null = null;
let neighborSaved: Record<string, unknown> | null = null;
const certificate = { id: '00000000-0000-0000-0000-0000000000c9', kind: 'ca', subject: 'O=Example,CN=Example Issuing CA',
  issuer: 'O=Example,CN=Example Root CA', names: [], notAfter: '2030-06-30T00:00:00Z', fingerprint: 'ab'.repeat(32),
  expiring: false };
const pinnedCertificate = { id: '00000000-0000-0000-0000-0000000000c8', kind: 'server', subject: 'CN=dc02.example.com',
  issuer: 'CN=dc02.example.com', names: ['dc02.example.com', 'DC02'], notAfter: new Date(Date.now() + 20 * 86_400_000).toISOString(),
  fingerprint: 'cd'.repeat(32), expiring: true };

test.beforeEach(async ({ page }) => {
  patched = null;
  posted = null;
  sourcePatched = null;
  neighborSaved = null;
  await mockApi(page);
});

/** The signed-in user and the API fixtures of every test (also for a page of a browser a test starts itself) */
async function mockApi(page: import('@playwright/test').Page) {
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
    if (path.endsWith(`/discovery/credentials/${account.id}`) && request.method() === 'PATCH') {
      patched = request.postDataJSON();
      return json(route, { ...account, ...patched });
    }
    if (path.endsWith('/discovery/credentials')) return json(route, { credentials: [account] });
    if (path.endsWith(`/discovery/sources/${source.id}`) && request.method() === 'PATCH') {
      sourcePatched = request.postDataJSON();
      return json(route, { status: 'updated', fullScan: true });
    }
    if (path.endsWith('/discovery/sources')) return json(route, { sources: [source] });
    if (path.endsWith('/discovery/trusted-certificates') && request.method() === 'POST') {
      posted = request.postDataJSON();
      return json(route, { added: [certificate], alreadyTrusted: 0 }, 201);
    }
    if (path.endsWith('/discovery/trusted-certificates')) return json(route, { certificates: posted ? [certificate] : [] });
    if (path.endsWith('/discovery/neighbor-groups')) return json(route, { groupIds: [] });
    if (path.endsWith('/discovery/neighbor-settings') && request.method() === 'PUT') {
      neighborSaved = request.postDataJSON();
      return json(route, neighborSaved);
    }
    if (path.endsWith('/discovery/neighbor-settings')) return json(route, { skipInterfaces: ['docker0', 'br-*'], defaults: ['docker0', 'br-*', 'veth*'] });
    if (path.endsWith('/discovery/probes')) return json(route, { enabled: false, jobs: [] });
    if (path.endsWith('/client-push/settings')) return json(route, { enabled: false });
    if (path.endsWith('/client-push/jobs')) return json(route, { jobs: [] });
    if (path.endsWith('/enrollment-tokens')) return json(route, { tokens: [] });
    if (path.endsWith('/api/v1/discovered')) return json(route, { rows: [], total: 0 });
    if (path.endsWith('/discovery/status')) return json(route, { methods: [] });
    if (path.endsWith('/discovery/data-sources')) return json(route, { oui: ouiSnapshot, eol: eolSynced });
    if (path.endsWith('/discovery/fingerprint')) {
      if (route.request().method() === 'PUT') { fingerprintSaved = route.request().postDataJSON(); return json(route, fingerprintSettings); }
      return json(route, fingerprintSettings);
    }
    if (path.endsWith('/discovery/eol-overrides')) return json(route, { overrides: [eolOverride], products: ['ubuntu', 'debian'] });
    if (path.endsWith('/discovery/rules')) return json(route, ruleList);
    if (path.endsWith('/discovery/ignore-rules')) return json(route, { rules: [ignoreRule] });
    if (path.endsWith('/groups')) return json(route, { groups: [] });
    // the block on Client push reads the whole payload (backend agent_presence._settings): {} crashed the page
    if (path.endsWith('/discovery/agent-presence')) return json(route, presenceSettings());
    return json(route, {});
  });
}

/** GET /discovery/agent-presence as the backend sends it (per kind and per group since 58edbcfd5) */
const presenceSettings = (over: Record<string, unknown> = {}) => ({ lostDays: 3, lostDaysWorkstation: 30, notifyBell: true,
  defaultLostDays: 3, defaultLostDaysWorkstation: 30, nodes: { server: 4, workstation: 7 }, groupRules: [], lost: 0, ...over });

const backLink = (page: import('@playwright/test').Page) =>
  page.getByRole('main').getByRole('link', { name: 'Settings', exact: true }).first();

test('discovery settings: an overview with one card per method that fits 1280x800, Configure opens each page', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/status'), (route) => json(route, { methods: [
    { method: `ad:${source.id}`, sourceId: source.id, name: 'Example domain', lastRunAt: '2026-12-16T08:00:00Z', lastOkAt: '2026-12-15T08:00:00Z',
      ok: false, counts: { computers: 58, full: true, dc: 'dc02.example.com', new: 3, removed: 1 }, failures: 1, lastErrorAt: '2026-12-16T08:00:00Z',
      lastError: 'dc01.example.com:636 closed the TLS handshake - the server has no certificate for LDAPS (a domain controller needs one)' }] }));
  await page.goto('/settings/discovery');
  await expect(page.getByRole('heading', { level: 1, name: 'Discovery settings' })).toBeVisible();
  await expect(backLink(page)).toHaveAttribute('href', '/settings');
  const cards = page.getByTestId('discovery-overview').getByRole('heading', { level: 2 });
  await expect(cards).toHaveText(['Active Directory', 'Passive neighbor discovery', 'Active subnet probe', 'Client push',
    'Trusted host keys', 'Reference data', 'Rules and exceptions']);
  // on/off, a one-line result, at most one problem line per card
  await expect(page.getByTestId('discovery-card-ad-state')).toHaveText('On');
  await expect(page.getByTestId('discovery-card-ad-result')).toHaveText('58 computers (full scan) from dc02.example.com - 3 new, 1 removed');
  await expect(page.getByTestId('discovery-card-ad-problem')).toHaveText('AD source Example domain: last run failed');
  await expect(page.getByTestId('discovery-card-ad-problem')).not.toContainText('TLS handshake');
  await expect(page.getByTestId('discovery-card-probe-state')).toHaveText('Off');
  await expect(page.getByTestId('discovery-card-push-result')).toHaveText('Linux over SSH; Windows agents: enrollment token');
  await expect(page.getByTestId('discovery-card-reference-result')).toHaveText('MAC vendors: bundled snapshot - OS end of life: synced');
  await expect(page.getByTestId('discovery-card-reference-problem')).toHaveText('The last sync failed - the data in use is older');
  await expect(page.getByTestId('discovery-eol-summary')).toHaveText(' - 1 date set by an admin');
  // the cards fit one screen: the last one ends above the fold, its Configure in view
  const last = await page.getByTestId('discovery-card-rules').boundingBox();
  expect(last!.y + last!.height).toBeLessThanOrEqual(800);
  await expect(page.getByTestId('discovery-card-rules-configure')).toBeInViewport();
  for (const [card, path, title] of [['ad', '/settings/discovery/ad', 'Active Directory'],
    ['neighbors', '/settings/discovery/neighbors', 'Passive neighbor discovery'], ['probe', '/settings/discovery/probe', 'Active subnet probe'],
    ['push', '/settings/discovery/push', 'Client push'], ['host-keys', '/settings/discovery/host-keys', 'Trusted host keys'], ['reference', '/settings/discovery/reference', 'Reference data'],
    ['rules', '/settings/discovery/rules', 'Classification rules']]) {
    await expect(page.getByTestId(`discovery-card-${card}-configure`)).toHaveAttribute('href', path);
    await page.getByTestId(`discovery-card-${card}-configure`).click();
    await expect(page).toHaveURL(new RegExp(`${path}$`));
    await expect(page.getByRole('heading', { level: 1, name: title })).toBeVisible();
    await expect(page.getByRole('main').getByRole('link', { name: 'Discovery settings', exact: true }).first())
      .toHaveAttribute('href', '/settings/discovery');
    await page.goBack();
  }
});

test('client push page: which way to install agents first, the same in one line before an account is added, no "untested"', async ({ page }) => {
  await page.goto('/settings/discovery/push');
  await expect(page.getByRole('main').getByRole('heading', { level: 2 }).first()).toHaveText('Which way to install agents');
  // Linux push is no longer marked untested; Windows push stays unavailable
  await expect(page.getByTestId('discovery-push')).not.toContainText('not yet tested');
  await expect(page.getByTestId('discovery-push')).toContainText('Windows push is not available');
  const ways = page.getByTestId('discovery-install-ways');
  await expect(ways.getByTestId('discovery-install-ways-few')).toContainText('A few hosts, by hand');
  await expect(ways.getByTestId('discovery-install-ways-tool')).toContainText('Ansible, Puppet, Salt, Intune, ConfigMgr, GPO or cloud-init');
  await expect(ways.getByTestId('discovery-install-ways-push')).toContainText('Never worth preparing hosts one by one');
  // two columns of sentences: they wrap, nothing is cut off at 1280 px
  await page.setViewportSize({ width: 1280, height: 800 });
  expect(await ways.locator('table').evaluate((table) => table.scrollWidth <= table.parentElement!.clientWidth)).toBe(true);
  const top = async (id: string) => (await page.getByTestId(id).boundingBox())!.y;
  expect(await top('discovery-install-ways')).toBeLessThan(await top('discovery-push-accounts'));
  // Add sits at the top of the accounts card, above the table; the form is a dialog that opens with the hint
  await expect(page.getByTestId('discovery-ssh-account-form')).toHaveCount(0);
  await expect(page.getByTestId('discovery-ssh-accounts-loading')).toHaveCount(0);
  // the first account row, or the empty line
  const first = page.locator('[data-testid^="discovery-account-"], [data-testid="discovery-ssh-accounts-empty"]').first();
  const list = (await first.boundingBox())!.y;
  expect(await top('discovery-ssh-account-add')).toBeLessThan(list);
  await page.getByTestId('discovery-ssh-account-add').click();
  await expect(page.getByRole('dialog', { name: 'Add SSH account' })).toBeVisible();
  const hint = page.getByTestId('discovery-ssh-account-form').getByTestId('discovery-install-ways-hint');
  await expect(hint).toContainText('Client push pays off only when an account already exists on the targets');
  await hint.getByRole('link', { name: 'Which way to install agents' }).click();
  await expect(page).toHaveURL(/\/settings\/discovery\/push#discovery-install-ways$/);
});

test('discovery settings: the sub-pages - forms closed until Add, one sentence of help, examples, the full AD error on its source', async ({ page }) => {
  await page.goto('/settings/discovery/ad');
  // the agent mode first and recommended (#610), then the server-side LDAPS sources with their accounts and certificates
  await expect(page.getByRole('heading', { level: 2 })).toHaveText(['Through a domain-joined agent · recommended',
    'Server-side LDAPS · optional', 'Read accounts', 'Trusted certificates', 'Status']);
  await expect(page.getByTestId('agent-source-form')).toHaveCount(0);
  await expect(page.getByText('not yet tested against a real domain')).toHaveCount(0);
  await expect(page.getByTestId('discovery-ad-accounts').getByTestId(`discovery-account-${account.id}`)).toBeVisible();
  await expect(page.getByTestId('discovery-ad-accounts').getByLabel('Test against (host)')).toHaveAttribute('placeholder', 'dc01.example.com');
  // every "Add ..." form stays closed until its button
  await expect(page.getByTestId('discovery-source-form')).toHaveCount(0);
  await expect(page.getByTestId('discovery-ad-account-form')).toHaveCount(0);
  await expect(page.getByTestId('discovery-certificate-form')).toHaveCount(0);
  await page.getByTestId('discovery-ad-account-add').click();
  await expect(page.getByTestId('discovery-ad-account-form').getByLabel('Username')).toHaveAttribute('placeholder', 'svc-octofleet@example.com');
  await page.keyboard.press('Escape');
  await page.getByTestId('discovery-source-add').click();
  await expect(page.getByLabel('AD domain')).toHaveAttribute('placeholder', 'example.com');
  await expect(page.getByLabel('Pin one domain controller')).toHaveAttribute('placeholder', 'dc01.example.com');
  await expect(page.getByLabel('Base DNs')).toHaveAttribute('placeholder', /OU=Workstations,DC=example,DC=com/);
  await expect(page.getByLabel('Additional LDAP filter')).toHaveAttribute('placeholder', '(operatingSystem=Windows*)');
  await page.getByTestId('discovery-source-form').getByRole('button', { name: 'Cancel' }).click();
  await expect(page.getByTestId('discovery-source-form')).toHaveCount(0);
  await expect(page.getByTestId('discovery-source-dc')).toHaveText('answered by dc02.example.com');
  await expect(page.getByTestId(`discovery-source-result-${source.id}`).locator('div')).toHaveText(
    ['58 computers - full scan, 10 s', 'dc02.example.com - 3 new, 1 removed']);
  // the full error in one place: the source row (with the no-CA docs link and the skipped DC)
  await expect(page.getByTestId('discovery-source-error')).toContainText('closed the TLS handshake');
  await expect(page.getByTestId(`discovery-source-skipped-${source.id}`)).toContainText('skipped: dc03.example.com');
  // R6-5: on a line of its own under the row, the table's width, at the table's type size - not in the domain column
  const skipped = await page.getByTestId(`discovery-source-skipped-${source.id}`).evaluate((list) => {
    const row = list.closest('tr')!; const table = list.closest('table')!;
    return { cells: row.querySelectorAll('td').length, size: getComputedStyle(list).fontSize,
      wide: list.getBoundingClientRect().width / table.getBoundingClientRect().width,
      own: (row.getAttribute('data-testid') ?? '').startsWith('discovery-source-skipped-row-') };
  });
  expect(skipped).toEqual({ cells: 1, size: '14px', wide: expect.any(Number), own: true });
  expect(skipped.wide).toBeGreaterThan(0.9);
  await expect(page.getByTestId('discovery-source-error').getByTestId('discovery-no-ca-docs')).toHaveAttribute(
    'href', /discovery\/ldaps\.md#c-no-ca-a-self-signed-certificate-per-dc$/);
  await expect(page.getByRole('button', { name: 'Disable', exact: true })).toBeVisible();

  await page.goto('/settings/discovery/push');
  await expect(page.getByRole('heading', { level: 2 })).toHaveText(['Which way to install agents', 'Client push',
    'Installation accounts (SSH)', 'Trusted host keys', 'Agents removed or lost', 'Agent installations']);  // b57f0157a: presence above the long list
  await expect(page.getByTestId('discovery-push-experimental')).toHaveCount(0);
  await expect(page.getByTestId('discovery-ssh-accounts-empty')).toHaveText(/No SSH accounts yet/);
  await page.getByTestId('discovery-ssh-account-add').click();
  await expect(page.getByTestId('discovery-ssh-account-form').getByLabel('Username')).toHaveAttribute('placeholder', 'octofleet-push');

  await page.goto('/settings/discovery/probe');
  // the firewall/IDS warning once, as one callout
  await expect(page.getByText(/intrusion detection system/)).toHaveCount(1);
  await expect(page.getByTestId('discovery-scan-warning')).toBeVisible();
  await expect(page.getByText('No probes yet.')).toBeVisible();
  await expect(page.getByTestId('discovery-probe-form')).toHaveCount(0);
  await page.getByTestId('discovery-probe-add').click();
  await expect(page.getByTestId('discovery-probe-form').getByLabel('Subnet', { exact: true })).toHaveAttribute('placeholder', '10.0.0.0/24');

  await page.goto('/settings/discovery/neighbors');
  await expect(page.getByText('No groups yet.', { exact: false })).toBeVisible();

  await page.goto('/settings/discovery/reference');
  await expect(page.getByTestId('discovery-data-oui-source')).toHaveText(
    /^Bundled snapshot of .* - the sync failed: timeout reaching https:\/\/standards-oui\.ieee\.org\.$/);
  await expect(page.getByTestId('discovery-data-eol-source')).toHaveText(/^From endoflife\.date, synced .* \(288 entries\)\.$/);
});

test('discovery settings: old links to sections of the long page land on the page each moved to', async ({ page }) => {
  for (const [anchor, path] of [['#discovery-push', '/settings/discovery/push'], ['#discovery-probes', '/settings/discovery/probe'],
    ['#discovery-ad', '/settings/discovery/ad'], ['#discovery-neighbors', '/settings/discovery/neighbors'],
    ['#discovery-data', '/settings/discovery/reference'], ['#discovery-misses', '/settings/discovery/rules#discovery-misses'],
    ['#discovery-eol', '/settings/discovery/eol'], ['#discovery-ignore-rules', '/settings/discovery/ignore']]) {
    await page.goto(`/settings/discovery${anchor}`);
    await expect(page).toHaveURL(new RegExp(`${path.replace(/[/#]/g, (c) => `\\${c}`)}$`));
    if (anchor === '#discovery-misses') await expect(page.getByTestId('discovery-misses')).toBeVisible();
  }
});

test('discovery account edit keeps the password when the field stays empty', async ({ page }) => {
  await page.goto('/settings/discovery/ad');
  await page.getByRole('button', { name: `Edit ${account.name}` }).click();
  await expect(page.getByText('Leave empty to keep the stored password.')).toBeVisible();
  await page.getByTestId('discovery-ad-account-form').locator('#discovery-ad-account-name').fill('AD reader');
  await page.getByRole('button', { name: 'Save account' }).click();
  await expect.poll(() => patched).toEqual({ name: 'AD reader', username: account.username, scope: null });
});

test('an AD source can be edited in full', async ({ page }) => {
  await page.goto('/settings/discovery/ad');
  await page.getByTestId(`discovery-source-${source.id}`).getByRole('button', { name: `Edit ${source.name}` }).click();
  const form = page.getByTestId('discovery-source-form');
  await expect(form.getByRole('heading', { name: `Edit source ${source.name}` })).toBeVisible();
  await expect(page.getByTestId('discovery-source-edit-note')).toContainText('next scan a full one');
  await expect(form.getByLabel('AD domain')).toHaveValue('example.com');
  await expect(form.getByLabel('Base DNs')).toHaveValue('OU=Workstations,DC=example,DC=com');
  await expect(form.getByLabel('Additional LDAP filter')).toHaveValue('(operatingSystem=Windows*)');
  await form.getByLabel('Base DNs').fill('OU=Servers,DC=example,DC=com\nOU=Laptops,DC=example,DC=com');
  await form.getByLabel('Pin one domain controller').fill('dc02.example.com');
  await form.getByRole('button', { name: 'Save source' }).click();
  await expect.poll(() => sourcePatched).toMatchObject({
    name: source.name, domain: 'example.com', host: 'dc02.example.com', credentialId: source.credential_id,
    baseDns: ['OU=Servers,DC=example,DC=com', 'OU=Laptops,DC=example,DC=com'], ldapFilter: '(operatingSystem=Windows*)',
    searchScope: 'subtree', scheduleMinutes: 60, staleDays: 90 });
});

test('enrollment tokens: back link, sections, example and empty state', async ({ page }) => {
  await page.goto('/settings/enrollment');
  await expect(page.getByRole('heading', { level: 1, name: 'Enrollment tokens' })).toBeVisible();
  await expect(backLink(page)).toHaveAttribute('href', '/settings');
  await expect(page.getByRole('heading', { level: 2, name: 'Create token' })).toBeVisible();
  await expect(page.getByRole('heading', { level: 2, name: 'Existing tokens' })).toBeVisible();
  await expect(page.getByLabel('Name')).toHaveAttribute('placeholder', 'Workstations rollout');
  await expect(page.getByText('No tokens yet.')).toBeVisible();
});

test('discovered: old URLs land on the one list with their filter, configuration is in Settings', async ({ page }) => {
  await page.goto('/without-agent?source=neighbor&search=srv');
  await expect(page).toHaveURL(/\/discovered\?source=neighbor&search=srv$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Discovered' })).toBeVisible();
  await expect(page.getByTestId('discovered-source')).toHaveValue('neighbor');
  await expect(page.getByTestId('discovered-empty')).toHaveText('No device matches the filters.');
  await page.goto('/discovered-systems');
  await expect(page).toHaveURL(/\/discovered\?source=pxe$/);
  await expect(page.getByTestId('discovered-source')).toHaveValue('pxe');
  await page.getByText('Reset filters').click();
  await expect(page).toHaveURL(/\/discovered$/);
  await expect(page.getByTestId('discovered-empty')).toHaveText(/No device without an agent found yet/);
  // nothing configurable on the list: no account picker, no manual target - those are in Settings -> Discovery
  await expect(page.getByLabel('Install on (host)')).toHaveCount(0);
  await page.goto('/settings/discovery/push');
  await expect(page.getByTestId('discovery-push-jobs').getByLabel('Install on (host)')).toHaveAttribute('placeholder', 'srv-01.example.com');
  await expect(page.getByTestId('settings-push-jobs-empty')).toBeVisible();
});

// Loading states: a list says "Loading" until its own answer arrives - an empty state ("No accounts yet") must never
// show before the data, and a failed load shows the error, not "empty". The API answers are held back until the test
// releases them; an observer in the page records every empty state that was ever rendered.
const sshAccount = { id: '00000000-0000-0000-0000-0000000000a2', name: 'Linux install', kind: 'ssh',
  username: 'octo-install', scope: '*.example.com' };
const group = { id: '00000000-0000-0000-0000-0000000000c1', name: 'Branch office' };
const probe = { id: '00000000-0000-0000-0000-0000000000d1', cidr: '10.0.0.0/24', status: 'done', found: 3 };
const token = { id: '00000000-0000-0000-0000-0000000000e1', name: 'Workstations rollout', expiresAt: null, maxUses: 5,
  currentUses: 1, isActive: true, revokedAt: null, targetGroupId: null };
const knownHost = { id: '00000000-0000-0000-0000-0000000000b9', kind: 'ca', hosts: '*.example.com', keyType: 'ssh-ed25519',
  fingerprint: 'SHA256:CaExample', createdBy: 'admin', createdAt: '2026-12-16T20:00:00Z' };
const job = { id: '00000000-0000-0000-0000-0000000000f2', host_id: '00000000-0000-0000-0000-0000000000f1',
  hostname: 'srv-01', fqdn: 'srv-01.example.com', ip: null, transport: 'ssh', status: 'awaiting_host_key',
  step: 'host_key_approval', attempt: 1, error: null, host_fingerprint: 'SHA256:ExampleFingerprint',
  created_at: '2026-12-15T08:05:00Z', updated_at: '2026-12-15T08:06:00Z' };
const row = { key: 'host:00000000-0000-0000-0000-0000000000f1', origin: 'host', id: '00000000-0000-0000-0000-0000000000f1',
  source: 'ad', sources: ['ad', 'neighbor'], hostname: 'srv-01', fqdn: 'srv-01.example.com', ip: '10.0.0.21',
  mac: '02a7000000f1', os_name: 'Ubuntu 24.04', ou: 'OU=Servers,DC=example,DC=com', first_seen: '2026-12-01T08:00:00Z',
  last_seen: '2026-12-15T08:00:00Z', last_logon: null, stale: false, ignored: false, pxe_status: null,
  manufacturer: null, model: null, details: {}, push: job, kind: 'linux', kind_confidence: 'high', ignored_rule: null,
  eol: { product: 'ubuntu', name: 'Ubuntu', release: '24.04', label: "24.04 'Noble Numbat' (LTS)", display: 'Ubuntu 24.04 (LTS)',
    state: 'supported', eolFrom: '2029-05-31', eoesFrom: '2034-04-25', override: null },
  classification: { kind: 'linux', confidence: 'high', by: 'rules', os: { name: 'Ubuntu', release: '24.04' }, evidence: [
    { type: 'ssh_banner', value: 'SSH-2.0-OpenSSH_9.6p1 Ubuntu-3ubuntu13.5',
      rules: [{ name: 'Ubuntu 24.04 OpenSSH package', kind: 'linux', origin: 'shipped' }] }] } };
const pxeRow = { ...row, kind: 'unknown', kind_confidence: 'low',
  eol: { product: 'ubuntu', name: 'Ubuntu', release: '16.04', label: "16.04 'Xenial Xerus' (LTS)", display: 'Ubuntu 16.04 (LTS)',
    state: 'unsupported', eolFrom: '2021-04-02', eoesFrom: '2026-04-02', override: null },
  classification: { kind: 'unknown', confidence: 'low', by: null, os: null, evidence: [{ type: 'pxe_model', value: 'X1' }] }, key: 'pxe:00000000-0000-0000-0000-0000000000f3', origin: 'pxe', id: '00000000-0000-0000-0000-0000000000f3',
  source: 'pxe', sources: ['pxe'], hostname: null, fqdn: null, ip: '10.0.0.30', mac: '02a7000000f3', os_name: null, ou: null,
  pxe_status: 'discovered', manufacturer: 'Example Corp', model: 'X1', push: null };

const adminRule = { id: '00000000-0000-0000-0000-0000000000a1', origin: 'admin', enabled: true, priority: 100, evidence: 'ssh_banner',
  pattern: '^SSH-2\\.0-OpenSSH_9\\.9$', kind: 'appliance', confidence: 'high', name: 'Example appliances', osName: null,
  osProduct: null, osRelease: null };
const shippedRule = { ...adminRule, id: '00000000-0000-0000-0000-0000000000a2', origin: 'shipped', pattern: '^SSH-2\\.0-mpSSH',
  kind: 'bmc', name: 'HPE iLO (mpSSH)' };
const ignoreRule = { id: '00000000-0000-0000-0000-0000000000b1', name: 'Example lab', enabled: true, cidr: '10.50.0.0/16',
  namePattern: 'lab-*', kind: null, source: 'neighbor' };
const ruleList = { rules: [adminRule, shippedRule], kinds: ['linux', 'appliance', 'bmc', 'unknown'], evidence: ['ssh_banner', 'pxe_model'] };

async function holdBack(page: import('@playwright/test').Page, answers: Record<string, unknown>) {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  await page.route((url) => url.pathname.includes('/api/') && Object.keys(answers).some((suffix) => url.pathname.endsWith(suffix)),
    async (route) => {
    await gate;
    const path = new URL(route.request().url()).pathname;
    const suffix = Object.keys(answers).find((key) => path.endsWith(key))!;
    return json(route, answers[suffix]);
  });
  await page.addInitScript(() => {
    const seen: string[] = [];
    (window as unknown as { emptySeen: string[] }).emptySeen = seen;
    new MutationObserver(() => {
      document.querySelectorAll('[data-testid$="-empty"]').forEach((el) => {
        const id = el.getAttribute('data-testid')!;
        if (!seen.includes(id)) seen.push(id);
      });
    }).observe(document, { childList: true, subtree: true });
  });
  return release;
}
const emptySeen = (page: import('@playwright/test').Page) =>
  page.evaluate(() => (window as unknown as { emptySeen: string[] }).emptySeen);

test('discovery settings: lists load before any empty state, a failed load shows the error', async ({ page }) => {
  const answers = {
    '/discovery/credentials': { credentials: [account, sshAccount] }, '/discovery/sources': { sources: [source] },
    '/discovery/probes': { enabled: true, jobs: [probe] }, '/groups': { groups: [group] },
    '/discovery/neighbor-groups': { groupIds: [group.id] }, '/discovery/trusted-certificates': { certificates: [certificate] },
    '/client-push/jobs': { jobs: [job] }, '/discovery/status': { methods: [] }, '/discovery/rules': ruleList,
    '/discovery/ignore-rules': { rules: [{ ...ignoreRule, hides: 3 }], ignoredByHand: 2 }, '/client-push/known-hosts': { entries: [knownHost] },
  };
  // each page of Settings -> Discovery: its lists say "Loading..." until their answer
  let release = await holdBack(page, answers);
  await page.goto('/settings/discovery/ad');
  for (const list of ['discovery-ad-accounts', 'discovery-certificates', 'discovery-sources', 'discovery-status']) {
    await expect(page.getByTestId(`${list}-loading`)).toHaveText('Loading...');
  }
  release();
  await expect(page.getByTestId(`discovery-account-${account.id}`)).toBeVisible();
  await expect(page.getByTestId(`discovery-source-${source.id}`)).toBeVisible();
  // no method has run yet: that is a real empty state, shown only after the answer
  expect(await emptySeen(page)).toEqual(['discovery-status-empty']);

  release = await holdBack(page, answers);
  await page.goto('/settings/discovery/push');
  for (const list of ['discovery-ssh-accounts', 'settings-push-jobs']) {
    await expect(page.getByTestId(`${list}-loading`)).toHaveText('Loading...');
  }
  release();
  await expect(page.getByTestId(`push-job-${job.id}`)).toBeVisible();

  release = await holdBack(page, answers);
  await page.goto('/settings/discovery/neighbors');
  await expect(page.getByTestId('discovery-groups-loading')).toHaveText('Loading...');
  release();
  await expect(page.getByLabel(group.name)).toBeChecked();

  release = await holdBack(page, answers);
  await page.goto('/settings/discovery/probe');
  await expect(page.getByTestId('discovery-probes-loading')).toHaveText('Loading...');
  await expect(page.getByLabel('Allow subnet probes')).toBeDisabled();
  release();
  await expect(page.getByRole('cell', { name: probe.cidr })).toBeVisible();

  // the rules have pages of their own: one summary line each on the overview, linked
  release = await holdBack(page, answers);
  await page.goto('/settings/discovery');
  release();
  await expect(page.getByTestId('discovery-card-rules-result')).toHaveText('1 admin rules, 1 shipped, 0 switched off');
  await expect(page.getByTestId('discovery-ignore-summary')).toHaveText(' - 1 rule, 2 by hand');
  await expect(page.getByRole('link', { name: 'Ignore rules' })).toHaveAttribute('href', '/settings/discovery/ignore');
});

test('discovery settings: a failed load says so instead of "No accounts yet"', async ({ page }) => {
  await page.route('**/discovery/credentials', (route) => json(route, { detail: 'database unavailable' }, 503));
  await page.goto('/settings/discovery/ad');
  await expect(page.getByTestId('discovery-ad-accounts-error')).toHaveText('Could not load: database unavailable');
  await expect(page.getByTestId('discovery-ad-accounts-empty')).toHaveCount(0);
  await page.goto('/settings/discovery/push');
  await expect(page.getByTestId('discovery-ssh-accounts-error')).toBeVisible();
  await page.goto('/settings/discovery/probe');
  await expect(page.getByTestId('discovery-probes-empty')).toBeVisible();
});

test('enrollment tokens and discovered: lists load before any empty state', async ({ page }) => {
  const release = await holdBack(page, {
    '/enrollment-tokens': { tokens: [token] }, '/api/v1/discovered': { rows: [row, pxeRow], total: 2 },
    '/client-push/jobs': { jobs: [job] }, '/discovery/credentials': { credentials: [sshAccount] },
  });
  await page.goto('/settings/enrollment');
  await expect(page.getByTestId('enrollment-tokens-loading')).toBeVisible();
  release();
  await expect(page.getByTestId(`enrollment-token-${token.id}`)).toBeVisible();
  expect(await emptySeen(page)).toEqual([]);

  await page.goto('/discovered');
  // one row per device: a badge per method, first and last seen, the install state inline
  const hostRow = page.getByTestId(`discovered-row-${row.key}`);
  await expect(hostRow.getByTestId('discovered-source-badge')).toHaveText(['AD', 'Neighbor']);
  await expect(hostRow.getByTestId('discovered-last-seen')).toHaveAttribute('title', /^first /);
  await expect(hostRow.getByTestId(`push-state-${job.id}`)).toContainText('Host key needs approval');
  await expect(hostRow.getByTestId(`push-state-${job.id}`)).toContainText('SHA256:ExampleFingerprint');
  await expect(hostRow.getByTestId('discovered-primary').getByRole('button', { name: 'Approve host key' })).toBeVisible();
  // an active installation: no second Install
  await expect(hostRow.getByRole('button', { name: 'Install agent' })).toHaveCount(0);
  const registryRow = page.getByTestId(`discovered-row-${pxeRow.key}`);
  await expect(registryRow.getByTestId('discovered-source-badge')).toHaveText(['PXE']);
  await expect(registryRow).toContainText('Example Corp X1');
  await expect(registryRow.getByRole('button', { name: 'Provision' })).toBeVisible();
  // kind, confidence and the rule that decided it; an unknown row offers a rule from its evidence
  await expect(hostRow.getByTestId('discovered-kind-cell')).toContainText('Linux high');
  await expect(hostRow.getByTestId('discovered-kind-evidence')).toHaveText('Ubuntu 24.04 OpenSSH package');
  await expect(hostRow.getByTestId('discovered-add-rule')).toHaveCount(0);
  await expect(registryRow.getByTestId('discovered-kind-cell')).toContainText('Unknown low');
  // end of life: red when unsupported, a plain line when supported
  await expect(registryRow.getByTestId('discovered-eol')).toHaveText('Ubuntu 16.04 (LTS) - unsupported since 2021-04');
  await expect(registryRow.getByTestId('discovered-eol').locator('.text-red-500')).toHaveCount(1);
  await expect(hostRow.getByTestId('discovered-eol')).toHaveText('Ubuntu 24.04 (LTS) - supported until 2029-05');
  await expect(registryRow.getByTestId('discovered-add-rule')).toHaveAttribute('href',
    `/settings/discovery/rules?add=1&row=${pxeRow.id}&ruleEvidence=pxe_model&ruleValue=X1`);
  await expect(page.getByTestId('discovered-count')).toHaveText('2 devices');
  expect(await emptySeen(page)).toEqual([]);

  // the installations are on the Jobs page too
  await page.goto('/jobs');
  await expect(page.getByTestId('jobs-push-jobs').getByTestId(`push-job-${job.id}`)).toContainText('srv-01.example.com');
});

test('discovered: a failed load shows the error, not "no devices"', async ({ page }) => {
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { detail: 'timeout' }, 504));
  await page.goto('/discovered');
  await expect(page.getByTestId('discovered-error')).toHaveText('Could not load: timeout');
  await expect(page.getByTestId('discovered-empty')).toHaveCount(0);
});

/** The install dialog's pre-check (client_push.precheck): every chosen host can be installed, its key known */
async function precheckOk(page: import('@playwright/test').Page, hostKey = 'known') {
  const asked: unknown[] = [];
  await page.route((url) => url.pathname.endsWith('/client-push/precheck'), (route) => {
    const body = route.request().postDataJSON() as { hostIds: string[]; credentialId: string };
    asked.push(body);
    return json(route, { hosts: body.hostIds.map((hostId) => ({ hostId, address: '10.0.0.21', ok: true, problems: [], hostKey })) });
  });
  return asked;
}

test('discovered: ignore a row and install with the chosen account', async ({ page }) => {
  const calls: string[] = [];
  const free = { ...row, push: null };
  await page.route((url) => url.pathname.includes('/api/v1/discovered') || url.pathname.includes('/push')
    || url.pathname.endsWith('/discovery/credentials'), async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/discovery/credentials')) {
      return json(route, { credentials: [sshAccount, { ...sshAccount, id: '00000000-0000-0000-0000-0000000000a3', name: 'Second' }] });
    }
    if (request.method() !== 'GET') calls.push(`${request.method()} ${path} ${request.postData() ?? ''}`);
    if (path.endsWith('/api/v1/discovered')) return json(route, { rows: [free], total: 1 });
    return json(route, { ok: true }, request.method() === 'POST' ? 202 : 200);
  });
  await precheckOk(page);
  await page.goto('/discovered');
  const line = page.getByTestId(`discovered-row-${free.key}`);
  await line.getByRole('button', { name: 'More actions for srv-01.example.com' }).click();
  await page.getByRole('menuitem', { name: 'Ignore', exact: true }).click();
  await expect.poll(() => calls[0]).toBe(`PATCH /api/v1/discovered/host/${free.id}/ignore {"ignored":true}`);
  await line.getByRole('button', { name: 'Install agent' }).click();
  const dialog = page.getByTestId('install-dialog');
  await dialog.getByTestId('install-dialog-account').selectOption({ label: 'Second - user octo-install - scope *.example.com' });
  await expect(dialog.getByTestId('install-dialog-sentence')).toHaveText('Installs the agent on srv-01.example.com as Second (octo-install).');
  expect(calls).toHaveLength(1);  // chosen, not started
  await dialog.getByTestId('install-dialog-install').click();
  await expect.poll(() => calls[1]).toBe(
    `POST /api/v1/without-agent/${free.id}/push {"credentialId":"00000000-0000-0000-0000-0000000000a3","transport":"ssh"}`);
});

test('discovery settings: an internal CA is added under Trusted certificates and listed', async ({ page }) => {
  await page.goto('/settings/discovery/ad');
  const block = page.getByTestId('discovery-certificates');
  await expect(block.getByTestId('discovery-certificates-empty')).toHaveText(/only public CAs are trusted/);
  await expect(block.getByLabel('Certificate (PEM)')).toHaveCount(0);
  await block.getByTestId('discovery-certificate-add').click();
  await expect(block.getByLabel('Certificate (PEM)')).toHaveAttribute('placeholder', /BEGIN CERTIFICATE/);
  await block.getByLabel('Certificate (PEM)').fill('-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----');
  await block.getByRole('button', { name: 'Add certificate' }).click();
  await expect(block.getByTestId('discovery-certificate-result')).toContainText('Added CA O=Example,CN=Example Issuing CA');
  expect(posted).toEqual({ pem: '-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----' });
  await expect(block.getByTestId(`discovery-certificate-${certificate.id}`)).toContainText('AB:AB:AB');
});

test('discovery settings: a scan under a second reads "<1 s", never "0 s"', async ({ page }) => {
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/sources'), (route) => json(route, { sources: [
    { ...source, last_result: { ...source.last_result, full: false, durationSeconds: 0.3 } }] }));
  await page.goto('/settings/discovery/ad');
  await expect(page.getByTestId(`discovery-source-result-${source.id}`).locator('div').first()).toHaveText(
    '58 computers - changes only (delta), <1 s');
});

test('<html lang> is the language the page is shown in, not the server\'s "de"', async ({ page }) => {
  await page.goto('/settings/discovery');
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');
  await page.addInitScript(() => localStorage.setItem('locale', 'es'));
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('lang', 'es');
});

test('discovery settings: one computer is "1 computer", not "1 computers"', async ({ page }) => {
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/sources'), (route) => json(route, { sources: [
    { ...source, last_result: { ...source.last_result, computers: 1 } }] }));
  await page.goto('/settings/discovery/ad');
  await expect(page.getByTestId(`discovery-source-result-${source.id}`).locator('div').first()).toHaveText(
    '1 computer - full scan, 10 s');
});

test('discovery settings: three trust cases, a pinned DC certificate that expires soon is amber', async ({ page }) => {
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/trusted-certificates'),
    (route) => json(route, { certificates: [pinnedCertificate] }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/sources'),
    (route) => json(route, { sources: [{ ...source, last_dc: 'dc02.example.com', certificate_expires: pinnedCertificate.notAfter }] }));
  await page.goto('/settings/discovery/ad');
  // the three cases behind "More" of the certificates card
  await expect(page.getByTestId('discovery-certificate-cases')).toBeHidden();
  await page.getByTestId('discovery-certificates').getByText('More', { exact: true }).click();
  await expect(page.getByTestId('discovery-certificate-cases').getByRole('listitem')).toHaveText([
    /^Recommended - your own AD CS PKI: paste the CA certificate/, /^No CA - a workaround for a few DCs or a test/,
    'Public CA: nothing to add.']);
  await expect(page.getByTestId('discovery-certificate-cases-docs')).toHaveAttribute(
    'href', /discovery\/ldaps\.md$/);
  const row = page.getByTestId(`discovery-certificate-${pinnedCertificate.id}`);
  await expect(row).toContainText('Pinned DC certificate');
  // the day the warning starts is shown next to the expiry: 30 days before it
  const warnDay = new Date(new Date(pinnedCertificate.notAfter).getTime() - 30 * 86_400_000);
  await expect(row.getByTestId('discovery-certificate-warns-from')).toContainText('Octofleet warns from');
  await expect(row.getByTestId('discovery-certificate-warns-from')).toContainText(String(warnDay.getUTCFullYear()));
  await expect(row).toContainText('dc02.example.com, DC02');
  await expect(row.getByTestId('discovery-certificate-expiring')).toHaveText(/expires in (19|20) days/);
  await expect(page.getByTestId('discovery-source-certificate')).toContainText("The DC's pinned certificate expires on");
});

// No silent gaps: every method's last run, counts and last error in Settings; a failed method is one line above the
// Discovered list; a row names its reverse DNS and SSH banner outcome - but not a resolver failure the method line
// already reports.
const statusMethods = [
  { method: `ad:${source.id}`, sourceId: source.id, name: 'Example domain', enabled: true, lastRunAt: '2026-12-16T08:00:00Z',
    lastOkAt: '2026-12-15T08:00:00Z', counts: {}, ok: false, lastErrorAt: '2026-12-16T08:00:00Z', failures: 4, durationSeconds: 31,
    lastError: "certificate not trusted (self-signed: CN=dc01.example.com) - paste this DC's certificate under Trusted certificates" },
  { method: 'ptr', lastRunAt: '2026-12-16T08:10:00Z', lastOkAt: null, ok: false, lastErrorAt: '2026-12-16T08:10:00Z',
    lastError: 'every lookup failed: timeout', counts: { total: 3, named: 0, nxdomain: 0, failed: 3, reasons: { timeout: 3 }, resolverDown: 'timeout' } },
  { method: 'probe', lastRunAt: '2026-12-16T08:10:00Z', lastOkAt: '2026-12-16T08:10:00Z', ok: true, lastError: null, lastErrorAt: null,
    counts: { cidr: '10.0.0.0/24', hits: 21, addresses: 256 }, failures: 0, durationSeconds: 195 },
  { method: 'ssh_banner', lastRunAt: '2026-12-16T08:10:00Z', lastOkAt: '2026-12-16T08:10:00Z', ok: true, lastError: null, lastErrorAt: null,
    counts: { total: 17, banner: 15, timeout: 2, reset: 0 } },
  { method: 'ad_dns', lastRunAt: '2026-12-16T08:12:00Z', lastOkAt: '2026-12-16T08:12:00Z', ok: true, lastError: null, lastErrorAt: null,
    counts: { total: 120, ok: 112, nxdomain: 6, failed: 2, reasons: { timeout: 2 }, conflicts: 3 } },
  { method: 'neighbor_ptr', lastRunAt: '2026-12-16T08:12:00Z', lastOkAt: '2026-12-16T08:12:00Z', ok: true, lastError: null,
    lastErrorAt: null, counts: { total: 40, named: 31, nxdomain: 9, failed: 0, reasons: {} } },
  { method: 'neighbor', lastRunAt: '2026-12-16T08:12:00Z', lastOkAt: '2026-12-16T08:12:00Z', ok: true, lastError: null, lastErrorAt: null,
    counts: { reports: 4, saved: 40, skipped: 0, filtered_broadcast: 1, filtered_interface: 2, cleaned_multicast: 5 } },
];

test('discovery settings: status per method with counts and the last error; a probe run says what it found', async ({ page }) => {
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/status'), (route) => json(route, { methods: statusMethods }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/probes'), (route) => json(route, { enabled: true, jobs: [
    { id: probe.id, cidr: '10.0.0.0/24', status: 'completed', found: 21, created_at: '2026-12-16T08:00:00Z', error: null,
      stats: { addresses: 256, hits: 21, ptr: { total: 21, named: 18, nxdomain: 2, failed: 1, reasons: { timeout: 1 } },
        ssh: { total: 17, banner: 15, timeout: 2, reset: 0 } } }] }));
  await page.goto('/settings/discovery');
  const ad = page.getByTestId(`discovery-status-ad:${source.id}`);
  await expect(ad).toContainText('AD source Example domain');
  await expect(ad).toContainText('last run failed');
  await expect(ad).toContainText('certificate not trusted');
  await expect(ad).toContainText('last run failed (4 in a row)');
  await expect(page.getByTestId(`discovery-status-duration-ad:${source.id}`)).toHaveText('took 31 s');
  await expect(page.getByTestId('discovery-status-duration-probe')).toHaveText('took 3 min');
  await expect(page.getByTestId('discovery-status-ptr')).toContainText('0 of 3 named, 0 without PTR record, 3 lookups failed (3 timeout)');
  await expect(page.getByTestId('discovery-status-probe')).toContainText('10.0.0.0/24: 21 of 256 addresses answered');
  await expect(page.getByTestId('discovery-status-ad_dns')).toContainText('AD names in DNS (A/AAAA)');
  await expect(page.getByTestId('discovery-status-ad_dns')).toContainText(
    '112 of 120 names resolved, 6 without a record, 2 lookups failed (2 timeout) - 3 computer accounts whose DNS name points to another computer');
  await expect(page.getByTestId('discovery-status-neighbor_ptr')).toContainText('31 of 40 named, 9 without PTR record, 0 lookups failed');
  // entries that are not devices, per reason - never dropped silently
  await expect(page.getByTestId('discovery-status-neighbor')).toContainText('3 filtered: 1 broadcast, 2 container or virtual bridge');
  await expect(page.getByTestId('discovery-status-neighbor')).toContainText('5 stored before the filter removed: 5 multicast');
  // the overview cards: one short line, the problem in one line
  await expect(page.getByTestId('discovery-card-ad-problem')).toHaveText('AD source Example domain: last run failed');
  // the probe page: each run in one short line, reverse DNS and SSH on expand
  await page.goto('/settings/discovery/probe');
  await expect(page.getByTestId(`discovery-probe-summary-${probe.id}`)).toContainText('10.0.0.0/24: 21 of 256 addresses answered');
  await expect(page.getByTestId(`discovery-probe-result-${probe.id}`)).toContainText(
    'Reverse DNS: 18 of 21 named, 2 without PTR record, 1 lookups failed (1 timeout)');
  await expect(page.getByTestId(`discovery-probe-result-${probe.id}`)).toContainText(
    'SSH: 15 of 17 sent a banner, 2 open without a banner (timeout), 0 closed or reset the connection');
});

test('discovery settings: probe limits, window and exclude list are saved; a run shows progress, Cancel and Resume', async ({ page }) => {
  let saved: Record<string, unknown> | null = null;
  const actions: string[] = [];
  const running = { id: probe.id, cidr: '10.40.0.0/16', status: 'running', found: 2, created_at: '2026-12-16T08:00:00Z', error: null,
    progress: { done: 4096, of: 65534 } };
  const stopped = { id: '00000000-0000-0000-0000-0000000000d2', cidr: '10.41.0.0/24', status: 'timed_out', found: 0,
    created_at: '2026-12-16T07:00:00Z', progress: { done: 128, of: 254 },
    error: 'stopped after the max run time (1 min) at address 128 of 254 (10.41.0.129); Resume continues from there' };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/probes'), (route) => json(route, {
    enabled: true, rate: 10, concurrency: 20, maxRunMinutes: 240, exclude: ['10.40.9.0/24'], maxAddresses: 65536,
    window: { start: '22:00', end: '05:00', days: [1, 2, 3, 4, 5], timezone: 'UTC' }, inWindow: false, jobs: [running, stopped] }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/probes/settings'), (route) => {
    saved = route.request().postDataJSON();
    return json(route, saved);
  });
  await page.route((url) => /\/discovery\/probes\/[^/]+\/(cancel|resume)$/.test(url.pathname), (route) => {
    actions.push(new URL(route.request().url()).pathname.split('/').slice(-2).join(' '));
    return json(route, { status: 'queued' });
  });
  await page.goto('/settings/discovery/probe');
  await expect(page.getByTestId('discovery-probe-window-state')).toContainText('Outside the probe window now');
  await expect(page.getByLabel('Exclude list')).toHaveValue('10.40.9.0/24');
  await expect(page.getByLabel('New targets per second')).toHaveValue('10');
  await expect(page.getByText('A /16 takes at least 110 min at this rate.')).toBeVisible();
  await expect(page.getByTestId(`discovery-probe-state-${running.id}`)).toContainText('Running');
  await expect(page.getByTestId(`discovery-probe-state-${running.id}`)).toContainText('4096 of 65534 addresses');
  await expect(page.getByTestId(`discovery-probe-state-${stopped.id}`)).toContainText('Stopped (max run time)');
  await page.getByTestId(`discovery-probe-state-${running.id}`).getByRole('button', { name: 'Cancel' }).click();
  await page.getByTestId(`discovery-probe-state-${stopped.id}`).getByRole('button', { name: 'Resume' }).click();
  await expect.poll(() => actions).toEqual([`${running.id} cancel`, `${stopped.id} resume`]);
  await page.getByLabel('New targets per second').fill('200');
  await page.getByLabel('Exclude list').fill('10.40.9.0/24\n10.40.10.5');
  await page.getByLabel('Sat').check();
  await page.getByRole('button', { name: 'Save limits and schedule' }).click();
  await expect.poll(() => saved).toEqual({ enabled: true, rate: 200, concurrency: 20, maxRunMinutes: 240, exclude: ['10.40.9.0/24', '10.40.10.5'],
    window: { start: '22:00', end: '05:00', days: [1, 2, 3, 4, 5, 6], timezone: 'UTC' } });
});

test('discovered: a failed method is one line, rows name their evidence', async ({ page }) => {
  const probeRow = { ...row, key: 'host:00000000-0000-0000-0000-0000000000f4', id: '00000000-0000-0000-0000-0000000000f4',
    source: 'probe', sources: ['probe'], hostname: null, fqdn: null, os_name: null, ou: null, push: null,
    details: { service: 'ssh', ssh: { status: 'banner', banner: 'SSH-2.0-mpSSH_0.2.1' }, ptr: { status: 'failed', reason: 'timeout' } } };
  const silentRow = { ...probeRow, key: 'host:00000000-0000-0000-0000-0000000000f5', id: '00000000-0000-0000-0000-0000000000f5', ip: '10.0.0.40',
    details: { service: 'ssh', ssh: { status: 'timeout' }, ptr: { status: 'nxdomain' } }, mac: 'da0000000001', vendor: { local: true } };
  Object.assign(probeRow, { mac: 'ac1f6b000001', vendor: { vendor: 'Super Micro Computer, Inc.', registry: 'MA-L', prefix: 'AC1F6B' } });
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [probeRow, silentRow], total: 2 }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/status'), (route) => json(route, { methods: statusMethods }));
  await page.goto('/discovered');
  const failures = page.getByTestId('discovered-method-failures');
  await expect(failures.getByRole('paragraph')).toHaveText([
    'AD source Example domain: last run failed - see Settings -> Discovery',
    'Reverse DNS: last run failed - see Settings -> Discovery']);
  // the full error on hover and on the method's own page
  await expect(failures.getByRole('paragraph').first()).toHaveAttribute('title', /certificate not trusted/);
  await expect(failures.getByRole('link').first()).toHaveAttribute('href', '/settings/discovery/ad');
  await expect(failures.getByRole('link').nth(1)).toHaveAttribute('href', '/settings/discovery/probe');
  // the resolver is down: the rows do not repeat it
  await expect(page.getByTestId(`discovered-row-${probeRow.key}`).getByTestId('discovered-evidence')).toHaveText(['SSH banner: SSH-2.0-mpSSH_0.2.1']);
  await expect(page.getByTestId(`discovered-row-${silentRow.key}`).getByTestId('discovered-evidence')).toHaveText(
    ['no PTR record', 'SSH port open, no banner (timeout)']);
  await expect(page.getByTestId(`discovered-row-${probeRow.key}`).getByTestId('discovered-vendor')).toHaveText('Super Micro Computer, Inc.');
  await expect(page.getByTestId(`discovered-row-${probeRow.key}`)).toContainText('ac:1f:6b:00:00:01');
  await expect(page.getByTestId(`discovered-row-${silentRow.key}`).getByTestId('discovered-vendor')).toHaveText(/locally administered/);
});

test('rules page: an old "Add rule from this" link opens the panel with the evidence, the device on top, and what it would classify', async ({ page }) => {
  const posted: unknown[] = [];
  const device = { ...row, key: 'host:00000000-0000-0000-0000-0000000000d1', id: '00000000-0000-0000-0000-0000000000d1', kind: 'unknown',
    fqdn: 'box-01.example.com', classification: { kind: 'unknown', confidence: 'low', by: 'rules', evidence: [
      { type: 'ssh_banner', value: 'SSH-2.0-OpenSSH_9.9' }] } };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [device], total: 1 }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/rules/test'), (route) =>
    json(route, { matches: [], patternMatches: true, reach: { count: 12, changing: 9, rows: [{ id: device.id, name: 'box-01.example.com', kind: 'unknown' }] } }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/rules'), (route) => {
    if (route.request().method() === 'POST') { posted.push(route.request().postDataJSON()); return json(route, adminRule, 201); }
    return json(route, ruleList);
  });
  // the old anchor on Settings -> Discovery lands on the rules page
  await page.goto('/settings/discovery?ruleEvidence=ssh_banner&ruleValue=SSH-2.0-OpenSSH_9.9#discovery-rules');
  await expect(page).toHaveURL(/\/settings\/discovery\/rules\?ruleEvidence=ssh_banner&ruleValue=SSH-2\.0-OpenSSH_9\.9&add=1$/);
  await page.goto(`/settings/discovery/rules?add=1&row=${device.id}&ruleEvidence=ssh_banner&ruleValue=SSH-2.0-OpenSSH_9.9`);
  const panel = page.getByTestId('discovery-rule-panel');
  await expect(panel.getByTestId('discovery-rule-device')).toContainText('For box-01.example.com');
  // one field per line, the pattern escaped from the example
  await expect(panel.getByLabel('Pattern')).toHaveValue('^SSH-2\\.0-OpenSSH_9\\.9$');
  await expect(panel.getByTestId('discovery-rule-preview')).toContainText('The pattern matches the example.');
  await expect(panel.getByTestId('discovery-rule-preview')).toContainText('No rule matches it now.');
  await expect(panel.getByTestId('discovery-rule-reach')).toContainText('Would classify 12 devices now (9 change kind)box-01.example.com');
  await panel.getByLabel('Kind', { exact: true }).selectOption('appliance');
  await panel.getByLabel('Name').fill('Example appliances');
  await panel.getByRole('button', { name: 'Add rule' }).click();
  await expect.poll(() => posted).toEqual([{ evidence: 'ssh_banner', pattern: '^SSH-2\\.0-OpenSSH_9\\.9$', kind: 'appliance',
    confidence: 'high', name: 'Example appliances', osName: null, enabled: true, priority: 100 }]);
  await expect(page).toHaveURL(/\/settings\/discovery\/rules$/);
});

test('rules page: grouped by evidence and foldable, searchable, full pattern on hover, shipped rules view-only', async ({ page }) => {
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/rules'), (route) => json(route, ruleList));
  await page.goto('/settings/discovery/rules');
  // the back link (with its arrow) above the title, besides the breadcrumb
  await expect(page.getByRole('link', { name: 'Discovery settings' }).filter({ has: page.locator('svg') })).toHaveAttribute('href', '/settings/discovery');
  const group = page.getByTestId('discovery-rule-group-ssh_banner');
  await expect(group.locator('summary')).toContainText('SSH banner');
  await expect(group.locator('summary')).toContainText('2 rules, 1 admin, 0 off');
  await expect(group.getByTestId(`discovery-rule-${adminRule.id}`).locator('td').nth(1)).toHaveAttribute('title', adminRule.pattern);
  await group.locator('summary').click();
  await expect(group.getByTestId(`discovery-rule-${adminRule.id}`)).toBeHidden();
  await page.getByTestId('discovery-rules-search').fill('iLO');
  await expect(page.getByTestId('discovery-rules-count')).toHaveText('1 of 2 rules');
  await page.getByTestId(`discovery-rule-${shippedRule.id}`).getByRole('button', { name: 'View' }).click();
  const panel = page.getByTestId('discovery-rule-panel');
  await expect(panel.getByLabel('Pattern')).toBeDisabled();
  await expect(panel.getByRole('button', { name: 'Save' })).toHaveCount(0);
  await panel.getByRole('button', { name: 'Close' }).last().click();  // the panel's own x is named Close too
  await page.getByTestId('discovery-rules-search').fill('');
  await page.getByTestId(`discovery-rule-${adminRule.id}`).getByRole('button', { name: 'Edit' }).click();
  await expect(page.getByTestId('discovery-rule-panel').getByLabel('Pattern')).toBeEnabled();
});

test('discovered: a row hidden by an ignore rule names the rule and has no Restore', async ({ page }) => {
  const byRule = { ...row, push: null, ignored: true, ignored_rule: { id: ignoreRule.id, name: 'Example lab' } };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [byRule], total: 1 }));
  await page.goto('/discovered?ignored=1');
  const shown = page.getByTestId(`discovered-row-${row.key}`);
  await expect(shown.getByTestId('discovered-ignored')).toHaveText('ignored by rule Example lab');
  await expect(shown.getByRole('button', { name: 'Restore' })).toHaveCount(0);
  await expect(shown.getByTestId('discovered-more')).toHaveCount(0);  // nothing to do on it: no menu
});

test('ignore page: what a rule hides (linked), a preview before save, and the rows ignored one by one', async ({ page }) => {
  const posted: unknown[] = [];
  let shownAgain: unknown = null;
  const byHand = { ...row, key: 'host:00000000-0000-0000-0000-0000000000e1', id: '00000000-0000-0000-0000-0000000000e1', fqdn: 'pc-0501.example.com',
    ignored: true, ignoredBy: { at: '2026-12-10T08:00:00Z', by: 'admin' } };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/ignore-rules'), (route) => {
    if (route.request().method() === 'POST') { posted.push(route.request().postDataJSON()); return json(route, ignoreRule, 201); }
    return json(route, { rules: [{ ...ignoreRule, hides: 3 }], ignoredByHand: 1 });
  });
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/ignore-rules/preview'), (route) =>
    json(route, { count: 4, rows: [{ key: 'host:x', name: 'prn-01.example.com', kind: 'printer', source: 'neighbor' }] }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [byHand], total: 1 }));
  await page.route((url) => url.pathname.endsWith(`/discovered/host/${byHand.id}/ignore`), (route) => {
    shownAgain = route.request().postDataJSON(); return json(route, {});
  });
  await page.goto('/settings/discovery#discovery-ignore-rules');
  await expect(page).toHaveURL(/\/settings\/discovery\/ignore$/);
  const rule = page.getByTestId(`discovery-ignore-rule-${ignoreRule.id}`);
  await expect(rule).toContainText('in 10.50.0.0/16, named lab-*, seen by Neighbor');
  await expect(rule.getByRole('link', { name: '3 devices' })).toHaveAttribute('href', `/discovered?view=ignored&ignore_rule=${ignoreRule.id}`);
  const hand = page.getByTestId(`discovery-by-hand-${byHand.key}`);
  await expect(hand).toContainText('pc-0501.example.com');
  await expect(hand).toContainText('by admin on');
  await hand.getByRole('button', { name: 'Show again' }).click();
  await expect.poll(() => shownAgain).toEqual({ ignored: false });
  // a new rule: one field per line, nothing to save without a condition, a preview before save
  await page.getByRole('button', { name: 'Add ignore rule' }).first().click();
  const panel = page.getByTestId('discovery-ignore-panel');
  await panel.getByLabel('Name', { exact: true }).fill('Example lab');
  await expect(panel.getByRole('button', { name: 'Add ignore rule' })).toBeDisabled();
  await panel.getByLabel('Subnet').fill('10.50.0.0/16');
  await panel.getByLabel('Kind').selectOption('printer');
  await expect(panel.getByTestId('discovery-ignore-preview')).toContainText('Would hide 4 devices that are shown now:prn-01.example.com (Printer, Neighbor)');
  await panel.getByRole('button', { name: 'Add ignore rule' }).click();
  await expect.poll(() => posted).toEqual([{ name: 'Example lab', cidr: '10.50.0.0/16', namePattern: null, kind: 'printer', source: null, enabled: true }]);
});

test('discovered: "Ignore similar" opens the ignore page with the row\'s subnet, kind and method', async ({ page }) => {
  const device = { ...row, push: null, ip: '10.60.1.23', kind: 'printer', source: 'neighbor' };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [device], total: 1 }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/ignore-rules/preview'), (route) => json(route, { count: 7, rows: [] }));
  await page.goto('/discovered');
  await page.getByTestId(`discovered-row-${row.key}`).getByTestId('discovered-more').click();
  await page.getByTestId('discovered-ignore-similar').click();
  await expect(page).toHaveURL(/\/settings\/discovery\/ignore\?add=1/);
  const panel = page.getByTestId('discovery-ignore-panel');
  await expect(panel.getByTestId('discovery-ignore-device')).toContainText('Started from srv-01.example.com');
  await expect(panel.getByLabel('Subnet')).toHaveValue('10.60.1.0/24');
  await expect(panel.getByLabel('Kind')).toHaveValue('printer');
  await expect(panel.getByTestId('discovery-ignore-preview')).toContainText('Would hide 7 devices');
});

test('discovered: the OU path is a line under the device with the full DN on hover; text filters have labels and examples', async ({ page }) => {
  const pc = { ...row, key: 'host:00000000-0000-0000-0000-0000000000d1', id: '00000000-0000-0000-0000-0000000000d1',
    ou: 'CN=PC-0101,OU=Workstations,OU=Units,DC=example,DC=com' };
  const inContainer = { ...pc, key: 'host:00000000-0000-0000-0000-0000000000d2', id: '00000000-0000-0000-0000-0000000000d2',
    ou: 'CN=PC-0102,CN=Computers,DC=example,DC=com' };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [pc, inContainer], total: 2 }));
  await page.goto('/discovered');
  const ou = page.getByTestId(`discovered-row-${pc.key}`).getByTestId('discovered-ou');
  await expect(ou).toHaveText('Units/Workstations');
  await expect(ou).toHaveAttribute('title', pc.ou);
  await expect(page.getByTestId(`discovered-row-${inContainer.key}`).getByTestId('discovered-ou')).toHaveText('Computers');
  await expect(page.getByLabel('Operating system', { exact: true })).toHaveAttribute('placeholder', 'e.g. Windows 11');
  await expect(page.getByLabel('OU', { exact: true })).toHaveAttribute('placeholder', 'e.g. Workstations');
  await expect(page.getByLabel('OU', { exact: true })).toHaveValue('');
});


test('one row per device: the other rows are listed as members, and the install history of all of them', async ({ page }) => {
  // installed twice, the agent removed after each: the state is the newest removal, the earlier install is folded
  const newest = { id: '00000000-0000-0000-0000-0000000000f8', status: 'succeeded', step: 'agent_online', createdAt: '2026-12-17T13:30:00Z',
    updatedAt: '2026-12-17T13:32:00Z', error: null, removed: { at: '2026-12-17T13:40:00Z', how: 'removed_on_device' } };
  const device = { ...row, source: 'manual', sources: ['manual', 'neighbor', 'probe'],
    push: { id: newest.id, status: 'succeeded', step: 'agent_online', attempt: 1, error: null, host_fingerprint: null,
      transport: 'ssh', updated_at: newest.updatedAt },
    agent_removed: { at: '2026-12-17T13:40:00Z', node: '00000000-0000-0000-0000-0000000000f9', hostname: 'srv-01' },
    members: [
      { origin: 'host', id: '00000000-0000-0000-0000-0000000000f5', source: 'neighbor', hostname: null, ip: '10.0.0.21',
        mac: '02a7000000f5', ignored: true },
      { origin: 'host', id: '00000000-0000-0000-0000-0000000000f6', source: 'probe', hostname: null, ip: '10.0.0.21', mac: null,
        ignored: false }],
    history: [newest,
      { id: '00000000-0000-0000-0000-0000000000f7', status: 'succeeded', step: 'agent_online', createdAt: '2026-12-16T20:03:00Z',
        updatedAt: '2026-12-16T20:05:00Z', error: null, removed: { at: '2026-12-17T08:00:00Z', how: 'node_deleted' } }] };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [device], total: 1 }));
  await page.goto('/discovered');
  const shown = page.getByTestId(`discovered-row-${device.key}`);
  await expect(shown.getByTestId('discovered-source-badge')).toHaveText(['Manual', 'Neighbor', 'Probe']);
  // what each method saw is in the row's names (linked); a member line only for what they do not say: ignored there
  await expect(shown.getByTestId('discovered-member')).toHaveText([
    'Also seen by Neighbor: 10.0.0.21, 02:a7:00:00:00:f5 - ignored there']);
  // the latest state first: the removal, the install under it - and said once (not again under the name)
  await expect(shown.getByTestId('push-state-text')).toHaveText(/^Agent removed on the device .+$/);
  await expect(shown.getByTestId('discovered-agent-removed')).toHaveCount(0);
  const history = shown.getByTestId('discovered-push-history');
  await expect(history.locator('summary')).toHaveText('1 earlier install');
  await expect(history.locator('summary')).toHaveAttribute('title', /^Installed .+ - agent removed .+ \(node deleted\)$/);
  await expect(history.locator('li')).toBeHidden();
  await history.locator('summary').click();
  await expect(history.locator('li')).toHaveText([/^Installed .+ - agent removed .+ \(node deleted\)$/]);
  await expect(page.locator('[data-testid^="discovered-row-"]')).toHaveCount(1);
});

test('discovered: every filter loads from the URL by the API name and writes it back; old names are rewritten', async ({ page }) => {
  const asked: URLSearchParams[] = [];
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => {
    asked.push(new URL(route.request().url()).searchParams);
    return json(route, { rows: [], total: 0 });
  });
  const urlParam = (name: string) => new URL(page.url()).searchParams.get(name);
  // each parameter alone, as a link has it: the API gets it, its control shows it, the address bar keeps it
  const cases: [string, string, string | null][] = [
    ['source', 'probe', 'discovered-source'], ['device_type', 'vm', 'discovered-type'], ['os_family', 'linux', 'discovered-os'],
    ['os_name', 'Debian', 'discovered-os-name'], ['ou', 'OU=Servers', 'discovered-ou-filter'], ['search', 'srv-01', 'discovered-search'],
    ['sort', 'last_seen', 'discovered-sort'], ['view', 'stale', null],
    ['row', '00000000-0000-0000-0000-0000000000e2', null], ['ignore_rule', '00000000-0000-0000-0000-0000000000e1', null]];
  for (const [name, value, control] of cases) {
    await page.goto(`/discovered?${name}=${encodeURIComponent(value)}`);
    await expect.poll(() => asked.at(-1)?.get(name), { message: name }).toBe(value);
    if (control) await expect(page.getByTestId(control), name).toHaveValue(value);
    await expect.poll(() => urlParam(name), { message: name }).toBe(value);
  }
  // ?kind= is from before Type and OS: a kind is an OS (linux, windows) or a type - it opens that filter
  await page.goto('/discovered?kind=printer');
  await expect(page.getByTestId('discovered-type')).toHaveValue('printer');
  await expect(page).toHaveURL(/\/discovered\?device_type=printer$/);
  await expect.poll(() => asked.at(-1)?.get('device_type')).toBe('printer');
  // each control writes its parameter, by the same name
  await page.goto('/discovered');
  await page.getByTestId('discovered-source').selectOption('neighbor');
  await page.getByTestId('discovered-type').selectOption('server');
  await page.getByTestId('discovered-os').selectOption('windows');
  await page.getByTestId('discovered-os-name').fill('Server 2022');
  await page.getByTestId('discovered-ou-filter').fill('OU=Lab');
  await page.getByTestId('discovered-search').fill('srv-02');
  await page.getByTestId('discovered-sort').selectOption('last_seen');
  const written = { source: 'neighbor', device_type: 'server', os_family: 'windows', os_name: 'Server 2022', ou: 'OU=Lab',
    search: 'srv-02', sort: 'last_seen' };
  for (const [name, value] of Object.entries(written)) await expect.poll(() => urlParam(name), { message: name }).toBe(value);
  // the list asks after the URL is written (router.replace, then the page's effect; the route handler hears it later
  // still): wait for a request with every filter, then check each by name
  await expect.poll(() => Object.entries(written).every(([name, value]) => asked.at(-1)?.get(name) === value),
    { message: 'the list asks with every filter' }).toBe(true);
  for (const [name, value] of Object.entries(written)) expect(asked.at(-1)?.get(name), name).toBe(value);
  // a reload shows the same list
  await page.reload();
  await expect(page.getByTestId('discovered-os')).toHaveValue('windows');
  await expect(page.getByTestId('discovered-os-name')).toHaveValue('Server 2022');
  // an old link (before the API names) opens the same filters, and the address bar is rewritten to the API names
  await page.goto('/discovered?type=vm&os=linux&osName=Debian&stale=1');
  await expect(page).toHaveURL(/\/discovered\?view=stale&device_type=vm&os_family=linux&os_name=Debian$/);
  await expect.poll(() => asked.at(-1)?.toString()).toBe('view=stale&device_type=vm&os_family=linux&os_name=Debian&limit=200&offset=0');
  // the other parameters on the page stay (an approval link)
  await page.goto('/discovered?os=linux&approve=00000000-0000-0000-0000-0000000000e3');
  await expect(page).toHaveURL(/\/discovered\?approve=00000000-0000-0000-0000-0000000000e3&os_family=linux$/);
});

test('discovered: Type and OS are two filters; an old ?kind=linux link filters by OS, a Linux VM shows its OS', async ({ page }) => {
  const asked: string[] = [];
  const vm = { ...row, push: null, kind: 'vm', device_type: 'vm', os_family: 'linux', os_confidence: 'medium',
    classification: { kind: 'vm', confidence: 'high', by: 'rules', os: null, type: 'vm', evidence: [
      { type: 'mac_prefix', value: '005056', rules: [{ name: 'VMware virtual NIC', kind: 'vm', origin: 'shipped' }] },
      { type: 'ssh_banner', value: 'SSH-2.0-OpenSSH_10.0p2 Debian-7' }],
      osFamily: { family: 'linux', confidence: 'medium', evidence: [{ type: 'ssh_banner', value: 'SSH-2.0-OpenSSH_10.0p2 Debian-7',
        why: 'Debian OpenSSH package (a Debian release before its first update, or Debian-based firmware)' }] } } };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => {
    asked.push(new URL(route.request().url()).search);
    return json(route, { rows: [vm], total: 1 });
  });
  await page.goto('/discovered?kind=linux&os=Debian');
  await expect(page.getByTestId('discovered-os')).toHaveValue('linux');
  await expect(page.getByTestId('discovered-type')).toHaveValue('');
  await expect(page.getByPlaceholder(/e\.g\./).first()).toBeVisible();
  await expect.poll(() => asked.at(-1)).toContain('os_family=linux');
  expect(asked.at(-1)).toContain('os_name=Debian');
  expect(asked.at(-1)).not.toContain('kind=');
  const cell = page.getByTestId(`discovered-row-${vm.key}`).getByTestId('discovered-kind-cell');
  await expect(cell).toContainText('Virtual machine high');
  await expect(cell.getByTestId('discovered-os-family')).toHaveText(/^OS: Linux \(medium\) - Debian OpenSSH package/);
  await page.getByTestId('discovered-type').selectOption('vm');
  await expect.poll(() => asked.at(-1)).toContain('device_type=vm');
  // the URL says it by the API's names: the old link was rewritten
  await expect(page).toHaveURL(/\/discovered\?device_type=vm&os_family=linux&os_name=Debian$/);
  await page.goto('/discovered?kind=computer');
  await expect(page.getByTestId('discovered-type')).toHaveValue('pc');
});

test('discovered: the list says when it changed (a node registered or was deleted) and reloads on focus', async ({ page }) => {
  let version = 'v1';
  let lists = 0;
  await page.clock.install();
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered/version'), (route) => json(route, { version }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => {
    lists += 1;
    return json(route, { rows: [{ ...row, push: null }], total: 1 });
  });
  await page.goto('/discovered');
  await expect(page.getByTestId(`discovered-row-${row.key}`)).toBeVisible();
  const loads = lists;
  await page.clock.runFor(31_000);
  await expect(page.getByTestId('discovered-changed')).toHaveCount(0);  // nothing changed: nothing said, nothing loaded
  expect(lists).toBe(loads);
  version = 'v2';
  await page.clock.runFor(31_000);
  await expect(page.getByTestId('discovered-changed')).toContainText('The list changed');
  expect(lists).toBe(loads);  // only the cheap check, not the list
  await page.getByTestId('discovered-changed').getByRole('button', { name: 'Refresh' }).click();
  await expect(page.getByTestId('discovered-changed')).toHaveCount(0);
  expect(lists).toBe(loads + 1);
  version = 'v3';
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect.poll(() => lists).toBe(loads + 2);  // back to the window with a change: reloaded at once
});

test('discovered: one account still asks - the accounts are read again when Install agent opens', async ({ page }) => {
  const calls: string[] = [];
  let accounts = [sshAccount];
  let credentialReads = 0;
  const free = { ...row, push: null };
  await page.route((url) => url.pathname.includes('/api/v1/discovered') || url.pathname.includes('/push')
    || url.pathname.endsWith('/discovery/credentials'), async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/discovery/credentials')) { credentialReads += 1; return json(route, { credentials: accounts }); }
    if (request.method() !== 'GET') calls.push(`${request.method()} ${path} ${request.postData() ?? ''}`);
    if (path.endsWith('/api/v1/discovered')) return json(route, { rows: [free], total: 1 });
    return json(route, { ok: true }, 202);
  });
  await precheckOk(page);
  await page.goto('/discovered');
  const line = page.getByTestId(`discovered-row-${free.key}`);
  await expect(line.getByRole('button', { name: 'Install agent' })).toBeVisible();
  const reads = credentialReads;
  // an account added in another tab after the page loaded: the dialog has it, and asks which one
  accounts = [sshAccount, { ...sshAccount, id: '00000000-0000-0000-0000-0000000000a4', name: 'Added later', username: 'svc-octofleet' }];
  await line.getByRole('button', { name: 'Install agent' }).click();
  await expect.poll(() => credentialReads).toBe(reads + 1);
  const dialog = page.getByTestId('install-dialog');
  await expect(dialog.getByTestId('install-dialog-install')).toBeDisabled();
  await expect(dialog.getByTestId('install-dialog-account').locator('option')).toHaveText(
    ['Choose an account', 'Linux install - user octo-install - scope *.example.com',
      'Added later - user svc-octofleet - scope *.example.com']);
  await dialog.getByRole('button', { name: 'Cancel' }).first().click();
  expect(calls).toEqual([]);
  // with one account: named and confirmed, never started by the first click
  accounts = [sshAccount];
  await line.getByRole('button', { name: 'Install agent' }).click();
  await expect(dialog.getByTestId('install-dialog-sentence')).toHaveText('Installs the agent on srv-01.example.com as Linux install (octo-install).');
  await expect(dialog.getByTestId('install-dialog-host')).toContainText('10.0.0.21');
  await expect(dialog.getByTestId('install-dialog-host')).toContainText('02:a7:00:00:00:f1');
  await expect(dialog.getByTestId('install-dialog-check')).toHaveText('The SSH host key is known: the install starts without a question.');
  expect(calls).toEqual([]);
  await dialog.getByTestId('install-dialog-install').click();
  await expect.poll(() => calls[0]).toBe(
    `POST /api/v1/without-agent/${free.id}/push {"credentialId":"00000000-0000-0000-0000-0000000000a2","transport":"ssh"}`);
});

test('discovered: one device is "1 device", not "1 devices"', async ({ page }) => {
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [row], total: 1 }));
  await page.goto('/discovered');
  await expect(page.getByTestId('discovered-count')).toHaveText('1 device');
});

test('discovery settings: fingerprinting is off, says it is a scan, edits ports and never shows the SNMP secret', async ({ page }) => {
  fingerprintSaved = null;
  await page.goto('/settings/discovery/probe');
  const block = page.getByTestId('discovery-fingerprint');
  // the scan warning once on the page, not in the fingerprinting card
  await expect(page.getByTestId('discovery-scan-warning')).toContainText('a probe is a port scan from the Octofleet server');
  await expect(block.getByText(/intrusion detection/)).toHaveCount(0);
  await expect(block.getByLabel('Fingerprint probed subnets')).not.toBeChecked();
  await expect(block.getByTestId('discovery-fingerprint-ports')).toHaveText(/443\/tcp.*623\/udp/);
  await expect(block.getByTestId('discovery-fingerprint-snmp-state')).toHaveText('An SNMP 2c account is set.');
  await expect(block.getByLabel('Community')).toHaveValue('');
  await block.getByLabel('Fingerprint probed subnets').check();
  await block.getByTestId('discovery-fingerprint-port-add').click();
  await block.getByLabel('Add port').fill('9100');
  await block.getByRole('button', { name: 'Add', exact: true }).click();
  await block.getByRole('button', { name: 'Remove port 623/udp' }).click();
  await block.getByRole('button', { name: 'Save fingerprinting' }).click();
  await expect.poll(() => fingerprintSaved).toEqual({ enabled: true, ports: [{ port: 443, proto: 'tcp' }, { port: 9100, proto: 'tcp' }],
    rate: 50, http: true, tls: true });
});

test('discovered: a fingerprinted row lists what answered and what failed', async ({ page }) => {
  const fingerprinted = { ...pxeRow, key: 'host:00000000-0000-0000-0000-0000000000f9', origin: 'host', id: '00000000-0000-0000-0000-0000000000f9',
    source: 'probe', sources: ['probe'], pxe_status: null, manufacturer: null, model: null, ip: '10.0.0.40', eol: null,
    details: { service: 'fingerprint', fingerprint: { openPorts: ['443/tcp', '623/udp'], methods: {
      https: { status: 'ok', title: 'Example BMC', server: 'Example-Server/1.0' },
      tls: { status: 'ok', subject: 'CN=bmc-01.example.com, O=Example', issuer: 'CN=bmc-01.example.com, O=Example' },
      redfish: { status: 'none', reason: 'HTTP 404' }, ipmi: { status: 'ok', ipmi: true },
      snmp: { status: 'timeout', reason: 'no answer on 161/udp within 2 s (2 tries)' } } } } };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [fingerprinted], total: 1 }));
  await page.goto('/discovered');
  const lines = page.getByTestId(`discovered-row-${fingerprinted.key}`).getByTestId('discovered-evidence');
  await expect(lines).toHaveText(['Open ports: 443/tcp, 623/udp', 'HTTPS: Example BMC (Server: Example-Server/1.0)',
    'Certificate: CN=bmc-01.example.com, O=Example (issuer: CN=bmc-01.example.com, O=Example)',
    'IPMI: a BMC answered the presence ping', 'SNMP: no answer on 161/udp within 2 s (2 tries)']);
});

test('discovery settings: an SSH key account shows its line and commands; a password account is asked to switch', async ({ page }) => {
  const keyAccount = { ...sshAccount, id: '00000000-0000-0000-0000-0000000000a3', name: 'Linux push key', username: 'octofleet-push',
    auth: 'key', keyFrom: ['192.0.2.10'], removeAfterInstall: true,
    keyLine: 'from="192.0.2.10",no-agent-forwarding,no-port-forwarding,no-X11-forwarding ssh-ed25519 AAAAC3Example octofleet-push-00000000-0000-0000-0000-0000000000a3',
    setupCommand: 'id octofleet-push >/dev/null 2>&1 || useradd --create-home --shell /bin/sh octofleet-push',
    previousKeyLine: 'from="192.0.2.10",no-agent-forwarding,no-port-forwarding,no-X11-forwarding ssh-ed25519 AAAAC3Old octofleet-push-00000000-0000-0000-0000-0000000000a3' };
  const legacy = { ...sshAccount, auth: 'password' };
  let patched: unknown = null;
  let rotated = false;
  await page.route((url) => url.pathname.includes('/discovery/credentials'), async (route) => {
    const request = route.request();
    if (request.method() === 'PATCH') { patched = request.postDataJSON(); return json(route, keyAccount); }
    if (request.method() === 'POST' && request.url().endsWith('/key')) { rotated = true; return json(route, keyAccount); }
    return json(route, { credentials: [keyAccount, legacy], outboundAddresses: ['192.0.2.10'] });
  });
  await page.goto('/settings/discovery/push');
  const panel = page.getByTestId(`discovery-key-${keyAccount.id}`);
  await expect(panel.getByTestId(`discovery-key-line-${keyAccount.id}`)).toHaveText(keyAccount.keyLine);
  await expect(panel.getByTestId(`discovery-key-setup-${keyAccount.id}`)).toContainText('useradd');
  await expect(panel.getByTestId(`discovery-key-previous-line-${keyAccount.id}`)).toHaveText(keyAccount.previousKeyLine);
  await expect(panel.getByLabel('Remove access after install')).toBeChecked();
  await panel.getByLabel('from= (addresses the targets see)').fill('192.0.2.10, 198.51.100.0/24');
  await panel.getByRole('button', { name: 'Save from=' }).click();
  await expect.poll(() => patched).toEqual({ keyFrom: ['192.0.2.10', '198.51.100.0/24'] });
  await expect(page.getByTestId(`discovery-account-${legacy.id}`).getByTestId('discovery-account-login')).toHaveText('Password - switch to a key');
  // one account's commands at a time, picked by name and user: the other account's block is not on the page
  await expect(page.getByTestId(`discovery-key-${legacy.id}`)).toHaveCount(0);
  await expect(page.getByTestId('discovery-key-account').locator('option')).toHaveText(
    ['Linux push key (user octofleet-push)', 'Linux install (user octo-install)']);
  await page.getByTestId('discovery-key-account').selectOption(legacy.id);
  await expect(panel).toHaveCount(0);
  const old = page.getByTestId(`discovery-key-${legacy.id}`);
  await expect(old).toContainText('This account logs in with a password');
  await old.getByRole('button', { name: 'Switch to a key' }).click();
  await page.getByTestId('discovery-new-key-confirm-confirm').click(); // the app's dialog, not the browser's
  await expect.poll(() => rotated).toBe(true);
  // a new SSH account has no password field: it gets a key
  await expect(page.getByTestId('discovery-ssh-account-form')).toHaveCount(0);
  await page.getByTestId('discovery-ssh-account-add').click();
  const form = page.getByTestId('discovery-ssh-account-form');
  await expect(form.getByLabel('Password')).toHaveCount(0);
  await expect(form).toContainText('A new SSH account gets its own Ed25519 key pair');
});

test('client push with an existing automation key: imported once, shown by fingerprint only, never removed, replaceable', async ({ page }) => {
  const imported = { ...sshAccount, id: '00000000-0000-0000-0000-0000000000a6', name: 'Automation', username: 'octo-automation',
    auth: 'imported', keyType: 'ssh-ed25519', keyFingerprint: 'SHA256:AutomationExample', scope: null, scopeMissing: true,
    removeAfterInstall: false };
  const posts: { url: string; body: unknown }[] = [];
  let accounts: unknown[] = [];
  await page.route((url) => url.pathname.includes('/discovery/credentials'), async (route) => {
    const request = route.request();
    if (request.method() === 'POST' || request.method() === 'PUT') {
      posts.push({ url: request.url(), body: request.postDataJSON() });
      accounts = [imported];
      return json(route, imported, 201);
    }
    return json(route, { credentials: accounts, outboundAddresses: [] });
  });
  await page.goto('/settings/discovery/push');
  await page.getByTestId('discovery-ssh-account-add').click();
  const form = page.getByTestId('discovery-ssh-account-form');
  await form.locator('#discovery-ssh-account-name').fill('Automation');
  await form.locator('#discovery-ssh-account-user').fill('octo-automation');
  await form.getByTestId('discovery-ssh-key-source-imported').check();
  await expect(form.getByTestId('discovery-ssh-import-trust')).toHaveText(
    "Octofleet then holds a key that is root on those hosts - the same trust as ConfigMgr's client push account. Limit it with a scope.");
  await expect(form.getByTestId('discovery-ssh-import-no-scope')).toBeVisible();
  const add = form.getByRole('button', { name: 'Add SSH account' });
  await expect(add).toBeDisabled();
  await form.getByLabel('Private key').fill('example private key file (the page passes it on unread)');
  await form.getByLabel('Passphrase').fill('example-passphrase');
  await form.locator('#discovery-ssh-account-scope').fill('*.example.com');
  await expect(form.getByTestId('discovery-ssh-import-no-scope')).toHaveCount(0);
  await add.click();
  await expect.poll(() => posts.length).toBe(1);
  expect(posts[0].url).toMatch(/\/discovery\/credentials\/imported-key$/);
  expect(posts[0].body).toEqual({ name: 'Automation', username: 'octo-automation', scope: '*.example.com',
    privateKey: 'example private key file (the page passes it on unread)', passphrase: 'example-passphrase' });
  // the form is empty again: the key is not kept in the page
  await expect(form.getByLabel('Private key')).toHaveCount(0);
  await expect(page.getByTestId(`discovery-account-${imported.id}`).getByTestId('discovery-account-login')).toHaveText('Imported key');
  const panel = page.getByTestId(`discovery-key-${imported.id}`);
  await expect(panel.getByTestId(`discovery-imported-key-${imported.id}`)).toHaveText(
    'Imported ssh-ed25519 key SHA256:AutomationExample - the key itself is never shown.');
  await expect(panel.getByTestId(`discovery-imported-no-scope-${imported.id}`)).toBeVisible();
  await expect(panel.getByTestId(`discovery-imported-kept-${imported.id}`)).toContainText('Octofleet never removes it after an install');
  await expect(panel.getByLabel('Remove access after install')).toHaveCount(0);
  await panel.getByTestId(`discovery-imported-replace-${imported.id}`).click();
  await panel.getByLabel('Private key').fill('example replacement key file');
  await panel.getByRole('button', { name: 'Save new key' }).click();
  await expect.poll(() => posts.length).toBe(2);
  expect(posts[1].url).toMatch(new RegExp(`/discovery/credentials/${imported.id}/imported-key$`));
  expect(posts[1].body).toEqual({ privateKey: 'example replacement key file' });
  await expect(panel).toContainText('Key replaced; the old one is deleted.');
});

test('client push from=: never the container address - Test shows what the target sees and offers it; Save from= says Saved', async ({ page }) => {
  const keyAccount = { ...sshAccount, id: '00000000-0000-0000-0000-0000000000a5', name: 'Linux push key', username: 'octofleet-push',
    auth: 'key', keyFrom: ['172.18.0.2'], fromInContainer: ['172.18.0.2'], removeAfterInstall: true,
    keyLine: 'from="172.18.0.2",no-agent-forwarding ssh-ed25519 AAAAC3Example octofleet-push-00000000-0000-0000-0000-0000000000a5',
    setupCommand: 'id octofleet-push' };
  const patches: unknown[] = [];
  await page.route((url) => url.pathname.includes('/discovery/credentials'), async (route) => {
    const request = route.request();
    if (request.method() === 'PATCH') { patches.push(request.postDataJSON()); return json(route, keyAccount); }
    if (request.url().endsWith('/test')) return json(route, { ok: true, seenFrom: '203.0.113.5', seenFromAllowed: false });
    return json(route, { credentials: [keyAccount], outboundAddresses: [] });
  });
  await page.goto('/settings/discovery/push');
  await expect(page.getByTestId(`discovery-key-container-from-${keyAccount.id}`)).toContainText(
    "from= names 172.18.0.2 - an address of the backend container's own network");
  await page.getByLabel('Test against (host)').last().fill('srv-01.example.com');
  await page.getByTestId(`discovery-account-${keyAccount.id}`).getByRole('button', { name: 'Test' }).click();
  const offer = page.getByTestId('discovery-ssh-seen-from');
  await expect(offer).toContainText('The target sees this server as 203.0.113.5 - use it for from=?');
  await offer.getByRole('button', { name: 'Use it' }).click();
  await expect.poll(() => patches[0]).toEqual({ keyFrom: ['203.0.113.5'] });
  await expect(page.getByTestId('discovery-ssh-test-result')).toContainText('from= now allows 203.0.113.5');
  const panel = page.getByTestId(`discovery-key-${keyAccount.id}`);
  await panel.getByLabel('from= (addresses the targets see)').fill('203.0.113.5, 198.51.100.0/24');
  await panel.getByRole('button', { name: 'Save from=' }).click();
  await expect(panel.getByTestId(`discovery-key-from-saved-${keyAccount.id}`)).toHaveText('Saved. Update the key line on the targets.');
});

test('client push scope: the field says what it takes, a bad entry is named; Test confirms from= when it matches', async ({ page }) => {
  const keyAccount = { ...sshAccount, id: '00000000-0000-0000-0000-0000000000a6', name: 'Linux push key', username: 'octofleet-push',
    auth: 'key', keyFrom: ['192.0.2.4'], fromInContainer: [], removeAfterInstall: true, scope: '192.0.2.96, *.example.com',
    keyLine: 'from="192.0.2.4",no-agent-forwarding ssh-ed25519 AAAAC3Example octofleet-push-00000000-0000-0000-0000-0000000000a6',
    setupCommand: 'id octofleet-push' };
  const tested: unknown[] = [];
  await page.route((url) => url.pathname.includes('/discovery/credentials'), async (route) => {
    const request = route.request();
    if (request.url().endsWith('/test')) {
      tested.push(request.postDataJSON());
      return json(route, { ok: true, address: '192.0.2.96', seenFrom: '192.0.2.4', seenFromAllowed: true, fromSet: true });
    }
    if (request.method() === 'PATCH') return json(route, { detail: "scope: 'srv_01' is not an IP address, network, domain or OU (e.g. ...)" }, 400);
    return json(route, { credentials: [keyAccount], outboundAddresses: [] });
  });
  await page.goto('/settings/discovery/push');
  const account = page.getByTestId(`discovery-account-${keyAccount.id}`);
  await expect(account).toContainText('192.0.2.96, *.example.com');  // a single host without /32
  await page.getByLabel('Test against (host)').last().fill('srv-push-01');
  await account.getByRole('button', { name: 'Test' }).click();
  await expect(page.getByTestId('discovery-ssh-test-result')).toHaveText(
    'Linux push key: Connection succeeded - the target sees this server as 192.0.2.4 (matches from=)');
  await expect(page.getByTestId('discovery-ssh-seen-from')).toHaveCount(0);
  expect(tested).toEqual([{ target: 'srv-push-01' }]);
  await account.getByRole('button', { name: 'Edit' }).click();
  const scope = page.getByLabel('Scope: IP addresses, networks, domains or an OU');
  await expect(scope).toHaveValue('192.0.2.96, *.example.com');
  await expect(page.getByText(/several entries comma-separated, e\.g\. 192\.0\.2\.96, 192\.0\.2\.0\/24, \*\.example\.com, ou:OU=Servers/))
    .toBeVisible();
  await scope.fill('192.0.2.96, srv_01');
  await page.getByRole('button', { name: 'Save account' }).click();
  await expect(page.getByText("scope: 'srv_01' is not an IP address")).toBeVisible();
});

test('copy over plain HTTP: the SSH key line copies without navigator.clipboard, a failed copy says so and selects the text', async ({ browserName }) => {
  test.skip(browserName !== 'chromium', 'maps a LAN name with a Chromium switch');
  // a LAN name, not localhost: the page is not a secure context and has no navigator.clipboard
  const browser = await chromium.launch({ args: ['--host-resolver-rules=MAP srv-01.example.com 127.0.0.1'] });
  try {
    const context = await browser.newContext();
    const page = await context.newPage();
    await mockApi(page);
    const keyAccount = { ...sshAccount, id: '00000000-0000-0000-0000-0000000000a4', name: 'Linux push key', username: 'octofleet-push',
      auth: 'key', keyFrom: ['192.0.2.10'], removeAfterInstall: true,
      keyLine: 'from="192.0.2.10" ssh-ed25519 AAAAC3Example octofleet-push-00000000-0000-0000-0000-0000000000a4',
      setupCommand: 'id octofleet-push >/dev/null 2>&1 || useradd --create-home --shell /bin/sh octofleet-push' };
    await page.route((url) => url.pathname.includes('/discovery/credentials'), (route) =>
      json(route, { credentials: [keyAccount], outboundAddresses: ['192.0.2.10'] }));
    await page.goto('http://srv-01.example.com:3107/settings/discovery/push');
    expect(await page.evaluate(() => [window.isSecureContext, 'clipboard' in navigator])).toEqual([false, false]);
    const copy = page.getByTestId(`discovery-key-line-${keyAccount.id}-copy`);
    await copy.click();
    await expect(copy).toHaveText('Copied');
    // what the fallback put on the clipboard, read from a secure page of the same browser
    await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: 'http://127.0.0.1:3107' });
    const reader = await context.newPage();
    await reader.goto('http://127.0.0.1:3107/login');
    expect(await reader.evaluate(() => navigator.clipboard.readText())).toBe(keyAccount.keyLine);
    await reader.close();

    // a browser that refuses both ways: the button says why, and the text is selected for Ctrl+C
    await page.evaluate(() => { document.execCommand = () => false; });
    await page.getByTestId(`discovery-key-setup-${keyAccount.id}-copy`).click();
    await expect(page.getByTestId(`discovery-key-setup-${keyAccount.id}-copy-failed`)).toHaveText('Copy failed - select the text and press Ctrl+C');
    expect(await page.evaluate(() => window.getSelection()?.toString())).toBe(keyAccount.setupCommand);
  } finally {
    await browser.close();
  }
});

test('agent installations: a new account is offered at once, Install says what is missing, the list follows a running job', async ({ page }) => {
  let accounts: unknown[] = [];
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/credentials'), async (route) => {
    if (route.request().method() === 'POST') {
      const created = { ...sshAccount, id: '00000000-0000-0000-0000-0000000000a6', name: 'New installer', auth: 'key', keyFrom: [] };
      accounts = [created];
      return json(route, created, 201);
    }
    return json(route, { credentials: accounts, outboundAddresses: [] });
  });
  // the job moves on while the page stays open: queued -> waiting for a host key -> waiting for the agent -> installed
  const states = [{ status: 'queued', step: 'queued' }, { status: 'awaiting_host_key', step: 'host_key_approval' },
    { status: 'waiting_for_agent', step: 'waiting_for_agent' }, { status: 'succeeded', step: 'agent_online' }];
  let polls = 0;
  let stage = 0;
  await page.route((url) => url.pathname.endsWith('/client-push/jobs'), (route) => {
    polls += 1;
    return json(route, { jobs: [{ ...job, ...states[stage], updated_at: `2026-12-15T08:0${stage}:00Z` }] });
  });
  await page.goto('/settings/discovery/push');
  const jobs = page.getByTestId('discovery-push-jobs');
  await expect(jobs.getByText('Add an SSH account', { exact: false })).toBeVisible();
  await expect(jobs.getByTestId('settings-push-jobs-missing')).toHaveText('Pick an installation account and a host');
  // the state in words only; the internal step on hover
  const state = page.getByTestId(`push-state-${job.id}`).getByTestId('push-state-text');
  await expect(state).toHaveText('Queued');
  await expect(state).toHaveAttribute('title', 'queued');
  stage = 1;
  await expect(state).toHaveText('Host key needs approval', { timeout: 8000 });
  await expect(state).not.toContainText('host_key_approval');
  await expect(jobs.getByTestId('settings-push-jobs-waiting')).toContainText('1 installation waits for a host key approval');
  await expect(page.getByTestId(`push-job-${job.id}`)).toHaveClass(/bg-amber/);
  // an account added on the page is in the picker without a reload
  // (the form opens with its Add button where it is closed)
  if (await page.getByTestId('discovery-ssh-account-add').count()) await page.getByTestId('discovery-ssh-account-add').click();
  const form = page.getByTestId('discovery-ssh-account-form');
  await form.locator('#discovery-ssh-account-name').fill('New installer');
  await form.locator('#discovery-ssh-account-user').fill('octofleet-push');
  await form.getByRole('button', { name: 'Add SSH account' }).click();
  await expect(jobs.getByLabel('Installation account')).toContainText('New installer');
  await expect(jobs.getByText('Add an SSH account', { exact: false })).toHaveCount(0);
  await jobs.getByLabel('Installation account').selectOption({ label: 'New installer' });
  await expect(jobs.getByTestId('settings-push-jobs-missing')).toHaveText('Enter a host');
  await jobs.getByLabel('Install on (host)').fill('srv-02.example.com');
  await expect(jobs.getByTestId('settings-push-jobs-missing')).toHaveCount(0);
  await expect(jobs.getByRole('button', { name: 'Install agent', exact: true })).toBeEnabled();
  // it keeps following the job until it is final, then stops
  stage = 2;
  await expect(state).toHaveText('Waiting for the agent', { timeout: 15000 });
  stage = 3;
  await expect(state).toHaveText('Installed', { timeout: 15000 });
  const settled = polls;
  await page.waitForTimeout(4000);
  expect(polls).toBe(settled);
});

test('the host key is approved in a dialog: the fingerprint typed from the target, exactly; the command to show it', async ({ page }) => {
  let approved: unknown = null;
  await page.route((url) => url.pathname.endsWith('/client-push/jobs'), (route) => json(route, { jobs: [job] }));
  await page.route((url) => url.pathname.endsWith('/approve-host-key'), (route) => {
    approved = route.request().postDataJSON();
    return json(route, { status: 'queued' });
  });
  let prompted = false;
  page.on('dialog', (dialog) => { prompted = true; void dialog.dismiss(); });
  await page.goto('/settings/discovery/push');
  await page.getByTestId(`push-state-${job.id}`).getByTestId('push-approve-host-key').click();
  const dialog = page.getByTestId('push-host-key-dialog');
  await expect(dialog.getByRole('heading')).toHaveText('Approve the SSH host key of srv-01.example.com');
  await expect(dialog.getByTestId('push-host-key-received')).toHaveText('SHA256:ExampleFingerprint');
  await expect(dialog).toContainText('Copy the fingerprint from the target (console or an existing session), not from this page:');
  await expect(dialog).toContainText('ssh-keygen -lf');
  const approve = dialog.getByTestId('push-host-key-approve');
  await expect(approve).toBeDisabled();
  await dialog.getByTestId('push-host-key-input').fill('SHA256:ExampleFingerprinX');
  await expect(dialog.getByTestId('push-host-key-mismatch')).toBeVisible();
  await expect(approve).toBeDisabled();
  await dialog.getByTestId('push-host-key-input').fill('SHA256:ExampleFingerprint');
  await approve.click();
  await expect.poll(() => approved).toEqual({ fingerprint: 'SHA256:ExampleFingerprint' });
  await expect(dialog).toHaveCount(0);
  expect(prompted).toBe(false); // no browser prompt
});

test('known hosts: lines are imported on Trusted host keys, waiting jobs approved from them on Client push', async ({ page }) => {
  let imported: unknown = null;
  await page.route((url) => url.pathname.endsWith('/client-push/known-hosts'), (route) => {
    imported = route.request().postDataJSON();
    return json(route, { added: { host: 2, ca: 1, revoked: 0 }, alreadyKnown: 0, skippedCount: 1,
      skipped: ['line 4: unsupported key type ssh-dss'] });
  });
  let listed = 0;
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys'), (route) => {
    listed += 1;
    return json(route, { total: imported ? 1 : 0, keyTypes: ['ssh-ed25519'], rows: imported ? [hostKeyRow({ key: 'group:' + knownHost.id,
      kind: 'ca', source: 'ca', sources: ['ca'], aliases: ['*.example.com'], fingerprint: 'SHA256:CaExample' })] : [] });
  });
  await page.route((url) => url.pathname.endsWith('/client-push/jobs'), (route) => json(route, { jobs: [job] }));
  let approvedKnown = false;
  await page.route((url) => url.pathname.endsWith('/client-push/jobs/approve-known'), (route) => {
    approvedKnown = true;
    return json(route, { approved: 1, refused: 0, queued: 0, waiting: 0 });
  });
  await page.goto('/settings/discovery/host-keys');
  await expect(page.getByTestId('discovery-host-keys-empty')).toHaveText(/every new host key needs an approval by hand/);
  const block = page.getByTestId('discovery-known-hosts-import');
  await expect(block.getByTestId('discovery-known-hosts-form')).toHaveCount(0);
  await block.getByTestId('discovery-known-hosts-add').click();
  const lines = 'srv-01.example.com,10.0.0.21 ssh-ed25519 AAAAC3Host\n@cert-authority *.example.com ssh-ed25519 AAAAC3Ca';
  await block.getByLabel('known_hosts lines').fill(lines);
  await block.getByRole('button', { name: 'Import', exact: true }).click();
  await expect.poll(() => imported).toEqual({ text: lines });
  await expect(block.getByTestId('discovery-known-hosts-result')).toContainText(
    'Imported: 2 host keys, 1 host CA, 0 revoked; 0 already known, 1 line skipped.');
  await expect(block.getByTestId('discovery-known-hosts-result')).toContainText('line 4: unsupported key type ssh-dss');
  await expect(page.getByTestId(`discovery-host-key-group:${knownHost.id}`)).toContainText('Host CA'); // the list was read again
  expect(listed).toBeGreaterThan(1);
  await page.goto('/settings/discovery/push');
  const jobs = page.getByTestId('discovery-push-jobs');
  await jobs.getByTestId('settings-push-jobs-approve-known').click();
  await expect.poll(() => approvedKnown).toBe(true);
  await expect(jobs.getByTestId('settings-push-jobs-approve-known-result')).toHaveText(
    '1 approved, 0 stopped (key mismatch), 0 queued for a certificate check, 0 still waiting');
});

const hostKeyRow = (over: Record<string, unknown>) => ({ key: 'group:00000000-0000-0000-0000-0000000000c1', kind: 'host', pinned: true,
  source: 'hand', sources: ['hand'], aliases: ['srv-01.example.com'], keyType: 'ssh-ed25519', fingerprint: 'SHA256:HandExample',
  by: 'admin', users: ['admin'], decisions: [{ source: 'hand', origin: 'push', host: 'srv-01.example.com', by: 'admin', at: '2026-12-16T20:00:00Z', pinned: true }],
  at: '2026-12-16T20:00:00Z', lastUsedAt: null, lastPushAt: null, lastTestAt: null, former: null, ...over });

test('trusted host keys: one paged list of every decision, searched on the server, Forget and Revoke one or many', async ({ page }) => {
  const rows = [hostKeyRow({}),
    hostKeyRow({ key: 'group:00000000-0000-0000-0000-0000000000c2', aliases: ['2001:db8:10:20:30:40:50:60'], fingerprint: 'SHA256:V6Example',
      by: 'operator', users: ['operator'], lastUsedAt: '2026-12-17T08:00:00Z' }),
    hostKeyRow({ key: 'group:00000000-0000-0000-0000-0000000000c3', pinned: false, source: 'imported', sources: ['imported'],
      aliases: ['|1|c2FsdA==|aGFzaA=='], fingerprint: 'SHA256:HashedExample' }),
    hostKeyRow({ key: 'group:00000000-0000-0000-0000-0000000000c4', kind: 'revoked', pinned: false, source: 'revoked', sources: ['revoked'],
      aliases: ['*'], fingerprint: 'SHA256:RevokedExample' })];
  const queries: URLSearchParams[] = [];
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys'), (route) => {
    const query = new URL(route.request().url()).searchParams;
    queries.push(query);
    const search = query.get('search') ?? '';
    const found = rows.filter((row) => (!search || JSON.stringify(row).includes(search)) && (!query.get('source') || row.source === query.get('source')));
    return json(route, { total: 120, keyTypes: ['ssh-ed25519'], rows: found });
  });
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys/summary'), (route) =>
    json(route, { counts: { hand: 2, imported: 1, ca: 1, revoked: 1 }, trusted: 4, revoked: 1, total: 5, mismatchJobs: 3, revokedJobs: 1,
      mismatchDays: 7 }));
  const actions: { path: string; body: unknown }[] = [];
  await page.route((url) => /\/client-push\/host-keys\/(forget|revoke)$/.test(url.pathname), (route) => {
    const path = new URL(route.request().url()).pathname.split('/').pop() ?? '';
    actions.push({ path, body: route.request().postDataJSON() });
    return json(route, path === 'forget' ? { forgotten: 2 } : { revoked: 1 });
  });
  const native: string[] = []; // the browser's own confirm is never used
  page.on('dialog', (dialog) => { native.push(dialog.message()); void dialog.dismiss(); });

  // Client push keeps one line; it leads to the page
  await page.goto('/settings/discovery/push');
  await expect(page.getByTestId('discovery-host-keys-line')).toContainText('4 trusted host keys, 1 revoked - Manage');
  await expect(page.getByTestId('discovery-host-keys-line')).toContainText('3 jobs stopped by a key mismatch in the last 7 days');
  await expect(page.getByTestId('discovery-host-keys-line')).toContainText('1 job stopped by a revoked key in the last 7 days');
  await page.getByTestId('discovery-host-keys-line').getByRole('link', { name: 'Manage' }).click();
  await expect(page).toHaveURL(/\/settings\/discovery\/host-keys$/);
  await expect(page.getByRole('heading', { name: 'Trusted host keys' })).toBeVisible();
  await expect(page.getByTestId('discovery-host-keys-counts')).toHaveText(
    '2 approved by hand, 1 imported, 1 host CA, 1 revoked - 3 jobs stopped by a key mismatch in the last 7 days'
    + ' - 1 job stopped by a revoked key in the last 7 days');

  // every source in one table; an IPv6 host; a hashed name stays hidden; the fingerprint is copyable
  const table = page.getByTestId('discovery-host-keys');
  await expect(table.getByTestId('discovery-host-key-source')).toHaveText(['Approved by hand', 'Approved by hand', 'Imported', 'Revoked']);
  await expect(page.getByTestId(`discovery-host-key-${rows[1].key}`)).toContainText('2001:db8:10:20:30:40:50:60');
  await expect(page.getByTestId(`discovery-host-key-${rows[2].key}`)).toContainText('(hashed host name)');
  await expect(page.getByRole('button', { name: 'Copy the fingerprint of srv-01.example.com' })).toBeVisible();
  await expect(page.getByTestId('discovery-host-keys-count')).toHaveText('120 entries');
  expect(queries.at(-1)?.get('limit')).toBe('50');
  await page.getByTestId('discovery-host-keys').getByRole('button', { name: 'Next', exact: true }).click();
  await expect.poll(() => queries.at(-1)?.get('offset')).toBe('50');

  // search and filter go to the server, from the first page
  await page.getByTestId('discovery-host-keys-search').fill('2001:db8:10');
  await expect.poll(() => queries.at(-1)?.get('search')).toBe('2001:db8:10');
  expect(queries.at(-1)?.get('offset')).toBe('0');
  await expect(table.getByTestId('discovery-host-key-source')).toHaveCount(1);
  await page.getByTestId('discovery-host-keys-search').fill('');
  await page.getByTestId('discovery-host-keys-source').selectOption('revoked');
  await expect.poll(() => queries.at(-1)?.get('source')).toBe('revoked');
  await page.getByTestId('discovery-host-keys-source').selectOption('');
  await page.getByLabel('Sort').selectOption('last_used');
  await expect.poll(() => queries.at(-1)?.get('sort')).toBe('last_used');

  // one row: Revoke, after the app's confirm that names the host and the fingerprint; Cancel sends nothing
  const confirm = page.getByTestId('discovery-host-keys-confirm');
  await page.getByTestId(`discovery-host-key-${rows[0].key}`).getByRole('button', { name: 'Revoke' }).click();
  await expect(confirm.getByRole('heading')).toHaveText('Revoke the host key of srv-01.example.com?');
  await expect(confirm.getByTestId('discovery-host-keys-confirm-entries')).toHaveText('srv-01.example.comssh-ed25519 SHA256:HandExample');
  await expect(confirm).toContainText('for every other host that has the same key');
  await expect(confirm.getByTestId('discovery-host-keys-confirm-cancel')).toBeFocused(); // Enter does not revoke
  await confirm.getByTestId('discovery-host-keys-confirm-cancel').click();
  await expect(confirm).toHaveCount(0);
  expect(actions).toEqual([]);
  await page.getByTestId(`discovery-host-key-${rows[0].key}`).getByRole('button', { name: 'Revoke' }).click();
  await confirm.getByRole('button', { name: 'Revoke' }).click();
  await expect.poll(() => actions).toEqual([{ path: 'revoke', body: { keys: [rows[0].key] } }]);
  await expect(page.getByTestId('discovery-host-keys-result')).toHaveText('1 key revoked');
  await expect(page.getByTestId(`discovery-host-key-${rows[3].key}`).getByRole('button', { name: 'Revoke' })).toHaveCount(0);

  // many: choose two, Forget names the count
  await page.getByLabel('Choose srv-01.example.com').check();
  await page.getByLabel('Choose 2001:db8:10:20:30:40:50:60').check();
  const bulk = page.getByTestId('discovery-host-keys-bulk');
  await expect(bulk).toContainText('2 chosen');
  await bulk.getByRole('button', { name: 'Forget' }).click();
  await expect(confirm.getByRole('heading')).toHaveText('Forget 2 host keys?');
  await expect(confirm.getByTestId('discovery-host-keys-confirm-entries').locator('li')).toHaveText([
    'srv-01.example.comssh-ed25519 SHA256:HandExample', '2001:db8:10:20:30:40:50:60ssh-ed25519 SHA256:V6Example']);
  await confirm.getByRole('button', { name: 'Forget' }).click();
  await expect.poll(() => actions.at(-1)).toEqual({ path: 'forget', body: { keys: [rows[0].key, rows[1].key] } });
  await expect(page.getByTestId('discovery-host-keys-result')).toHaveText('2 entries forgotten');
  await expect(bulk).toHaveCount(0);
  // a revoked entry: Forget takes the revocation back
  await page.getByTestId(`discovery-host-key-${rows[3].key}`).getByRole('button', { name: 'Forget' }).click();
  await expect(confirm.getByRole('heading')).toHaveText('Take back the revocation of SHA256:RevokedExample?');
  await expect(confirm.getByTestId('discovery-host-keys-confirm-entries')).toContainText('Revoked everywhere (*)'); // no record
  await page.keyboard.press('Escape');
  await expect(confirm).toHaveCount(0);
  expect(native).toEqual([]);
});

test('trusted host keys: one entry per key and host, its names and addresses listed, Forget sends the entry', async ({ page }) => {
  const entry = hostKeyRow({ aliases: ['srv-01', 'srv-01.example.com', '192.0.2.96'], sources: ['hand', 'imported'], users: ['admin', 'operator'],
    decisions: [{ source: 'hand', host: 'srv-01', by: 'admin', at: '2026-12-16T20:00:00Z', pinned: true },
      { source: 'hand', host: 'srv-01.example.com', by: 'operator', at: '2026-12-16T20:05:00Z', pinned: true },
      { source: 'imported', host: '192.0.2.96', by: 'admin', at: '2026-12-16T19:00:00Z', pinned: false }] });
  const searches: string[] = [];
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys'), (route) => {
    searches.push(new URL(route.request().url()).searchParams.get('search') ?? '');
    return json(route, { total: 1, keyTypes: ['ssh-ed25519'], rows: [entry] });
  });
  let sent: unknown = null;
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys/forget'), (route) => {
    sent = route.request().postDataJSON();
    return json(route, { forgotten: 1 });
  });
  await page.goto('/settings/discovery/host-keys');
  const row = page.getByTestId(`discovery-host-key-${entry.key}`);
  await expect(row.getByTestId('discovery-host-key-hosts')).toHaveText('srv-01srv-01.example.com, 192.0.2.96');
  await expect(row.getByTestId('discovery-host-key-source')).toContainText('Approved by hand, Imported');
  await expect(row).toContainText('admin, operator');
  await expect(page.getByTestId('discovery-host-keys-count')).toHaveText('1 entry');
  await page.getByTestId('discovery-host-keys-search').fill('192.0.2.96');
  await expect.poll(() => searches.at(-1)).toBe('192.0.2.96');
  await row.getByRole('button', { name: 'Forget' }).click();
  const confirm = page.getByTestId('discovery-host-keys-confirm');
  await expect(confirm.getByRole('heading')).toHaveText('Forget the host key of srv-01?');
  await expect(confirm.getByTestId('discovery-host-keys-confirm-entries')).toContainText('srv-01, srv-01.example.com, 192.0.2.96');
  await confirm.getByRole('button', { name: 'Forget' }).click();
  await expect.poll(() => sent).toEqual({ keys: [entry.key] });
});

test('trusted host keys: each decision says whether a Test or a push pinned it; last push and last test apart', async ({ page }) => {
  const entry = hostKeyRow({ aliases: ['srv-01', '192.0.2.96'], sources: ['first_use', 'imported'], users: ['admin'],
    lastUsedAt: '2026-12-17T09:00:00Z', lastPushAt: '2026-12-17T09:00:00Z', lastTestAt: '2026-12-17T08:00:00Z',
    decisions: [{ source: 'first_use', origin: 'test', host: 'srv-01', by: null, at: '2026-12-16T20:00:00Z', pinned: true },
      { source: 'imported', origin: 'import', host: '192.0.2.96', by: 'admin', at: '2026-12-16T19:00:00Z', pinned: false },
      // a name trusted by its address's pin: no "Approved by hand, pinned by a Test" for it
      { source: 'first_use', origin: 'address', address: '192.0.2.96', host: 'srv-01.example.com', by: null, at: '2026-12-16T21:00:00Z', pinned: true }] });
  const unused = hostKeyRow({ key: 'group:00000000-0000-0000-0000-0000000000c9', aliases: ['srv-09.example.com'] });
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys'), (route) =>
    json(route, { total: 2, keyTypes: ['ssh-ed25519'], rows: [entry, unused] }));
  await page.goto('/settings/discovery/host-keys');
  const row = page.getByTestId(`discovery-host-key-${entry.key}`);
  await expect(row.getByTestId('discovery-host-key-decisions').locator('li')).toHaveText([
    'srv-01: Approved automatically (first use), pinned by a Test', '192.0.2.96: Imported, imported line (admin)',
    'srv-01.example.com: trusted via the pin of 192.0.2.96']);
  await expect(page.getByTestId(`discovery-host-key-${unused.key}`).getByTestId('discovery-host-key-decisions'))
    .toHaveText('srv-01.example.com: Approved by hand, pinned by a push (admin)');
  await expect(row.getByTestId('discovery-host-key-used')).toContainText('Last push: ');
  await expect(row.getByTestId('discovery-host-key-used')).toContainText('Last test: ');
  await expect(page.getByTestId(`discovery-host-key-${unused.key}`).getByTestId('discovery-host-key-used')).toHaveText('never');
  await expect(page.getByLabel('Sort').locator('option[value="last_used"]')).toHaveText('Last used (push or Test)');
});

test('trusted host keys: a revoked key keeps the hosts it was trusted for and who trusted it, for the record', async ({ page }) => {
  const revoked = hostKeyRow({ key: 'group:00000000-0000-0000-0000-0000000000ca', kind: 'revoked', pinned: false, source: 'revoked',
    sources: ['revoked'], aliases: ['*'], users: ['operator'], fingerprint: 'SHA256:RevokedExample', decisions: [],
    former: { hosts: ['srv-01', '192.0.2.96'], trustedBy: [{ source: 'imported', by: 'admin' }, { source: 'first_use', by: null }] } });
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys'), (route) =>
    json(route, { total: 1, keyTypes: ['ssh-ed25519'], rows: [revoked] }));
  await page.goto('/settings/discovery/host-keys');
  const record = page.getByTestId(`discovery-host-key-${revoked.key}`).getByTestId('discovery-host-key-former');
  await expect(record).toContainText('Was trusted for srv-01, 192.0.2.96');
  await expect(record).toContainText('imported by admin, approved on first use; revoked by operator at ');
  await expect(page.getByTestId(`discovery-host-key-${revoked.key}`).getByTestId('discovery-host-key-source')).toHaveText('Revoked');
  // its Forget dialog names the hosts it was trusted for, not "*"
  await page.getByTestId(`discovery-host-key-${revoked.key}`).getByRole('button', { name: 'Forget' }).click();
  await expect(page.getByTestId('discovery-host-keys-confirm-entries')).toContainText(
    'Revoked everywhere - was trusted for srv-01, 192.0.2.96');
  await expect(page.getByTestId('discovery-host-keys-confirm-entries')).not.toContainText('*');
});

test('client push: a revoked key is not counted as trusted; a host with an agent is named in the form, its node linked', async ({ page }) => {
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys/summary'), (route) =>
    json(route, { counts: { hand: 0, imported: 0, ca: 0, revoked: 1 }, trusted: 0, revoked: 1, total: 1, mismatchJobs: 1, mismatchDays: 7 }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/credentials'), (route) =>
    json(route, { credentials: [sshAccount], outboundAddresses: [] }));
  await page.route((url) => url.pathname.endsWith('/client-push/jobs'), (route) => json(route, { jobs: [] }));
  const nodeId = '00000000-0000-0000-0000-0000000000d1';
  let sent: unknown = null;
  await page.route((url) => url.pathname.endsWith('/client-push/manual'), (route) => {
    sent = route.request().postDataJSON();
    return json(route, { detail: { code: 'has_agent', message: '192.0.2.96 already has an agent: srv-01', target: '192.0.2.96',
      node: { id: nodeId, hostname: 'srv-01' } } }, 409);
  });
  await page.goto('/settings/discovery/push');
  await expect(page.getByTestId('discovery-host-keys-line')).toContainText('0 trusted host keys, 1 revoked - Manage');
  await expect(page.getByTestId('discovery-host-keys-line')).toContainText('1 job stopped by a key mismatch in the last 7 days');
  const jobs = page.getByTestId('discovery-push-jobs');
  await jobs.getByLabel('Installation account').selectOption({ label: sshAccount.name });
  await jobs.getByLabel('Install on (host)').fill('192.0.2.96');
  await jobs.getByRole('button', { name: 'Install agent', exact: true }).click();
  await expect.poll(() => sent).toEqual({ credentialId: sshAccount.id, transport: 'ssh', target: '192.0.2.96' });
  const refused = jobs.getByTestId('settings-push-jobs-refused');
  await expect(refused).toHaveText('192.0.2.96 already has an agent: srv-01');
  await expect(refused.getByRole('link', { name: 'srv-01' })).toHaveAttribute('href', `/nodes/${nodeId}`);
  await expect(page.getByText('API error')).toHaveCount(0); // no generic toast
});

test('trusted host keys: read-only for a user without nodes:push', async ({ page }) => {
  await page.route((url) => url.pathname.endsWith('/auth/me'), (route) => json(route, { ...user, is_superuser: false, roles: ['viewer'] }));
  await page.route((url) => url.pathname.endsWith('/auth/permissions'), (route) => json(route, { permissions: ['settings:read'] }));
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys'), (route) =>
    json(route, { total: 1, keyTypes: ['ssh-ed25519'], rows: [hostKeyRow({})] }));
  await page.goto('/settings/discovery/host-keys');
  await expect(page.getByTestId('discovery-host-key-source')).toHaveText('Approved by hand');
  await expect(page.getByRole('button', { name: 'Forget' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Revoke' })).toHaveCount(0);
  await expect(page.getByRole('checkbox')).toHaveCount(0);
  await expect(page.getByTestId('discovery-known-hosts-add')).toHaveCount(0);
});

test('the amber counts of jobs a host key stopped are links: one job opens its Details, several the filtered list', async ({ page }) => {
  const stoppedJob = { ...job, status: 'failed', step: 'host_key_mismatch', error: 'The SSH host key of srv-01.example.com was refused' };
  const other = { ...stoppedJob, id: '00000000-0000-0000-0000-0000000000f9', fqdn: 'srv-02.example.com', hostname: 'srv-02' };
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys/summary'), (route) =>
    json(route, { counts: { hand: 1, imported: 0, ca: 0, revoked: 0 }, trusted: 1, revoked: 0, total: 1, mismatchJobs: 1, revokedJobs: 4,
      mismatchDays: 7, stoppedJobs: [{ id: stoppedJob.id, reason: 'mismatch', target: 'srv-01.example.com' },
        { id: other.id, reason: 'revoked', target: 'srv-02.example.com' }] }));
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys'), (route) =>
    json(route, { total: 0, keyTypes: [], rows: [] }));
  const lists: string[] = [];
  await page.route((url) => url.pathname.includes('/client-push/jobs'), (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith(`/client-push/jobs/${stoppedJob.id}`)) return json(route, { ...stoppedJob, target: 'srv-01.example.com',
      account: { id: sshAccount.id, name: sshAccount.name }, install_output: null, install_exit_code: null, steps: [] });
    lists.push(url.searchParams.get('stopped') ?? '');
    return json(route, { jobs: url.searchParams.get('stopped') === 'revoked' ? [other] : [stoppedJob, other] });
  });
  await page.goto('/settings/discovery/host-keys');
  const mismatch = page.getByTestId('discovery-host-keys-counts').getByTestId('discovery-host-keys-mismatchJobs');
  // one job: named, a link to its Details; more jobs than named: the count, a link to the filtered list
  await expect(mismatch).toHaveText(' - 1 job stopped by a key mismatch on srv-01.example.com in the last 7 days');
  await expect(mismatch.getByRole('link')).toHaveAttribute('href', `/settings/discovery/push?job=${stoppedJob.id}`);
  const revoked = page.getByTestId('discovery-host-keys-counts').getByTestId('discovery-host-keys-revokedJobs');
  await expect(revoked).toHaveText(' - 4 jobs stopped by a revoked key in the last 7 days');
  await expect(revoked.getByRole('link')).toHaveAttribute('href', '/settings/discovery/push?stopped=revoked');
  await mismatch.getByRole('link').click();
  await expect(page.getByTestId('push-job-detail')).toBeVisible();
  await expect(page.getByTestId('push-job-detail').getByRole('heading', { name: 'Installation on srv-01.example.com' })).toBeVisible();
  await page.goto('/settings/discovery/push?stopped=revoked');
  await expect(page.getByTestId('settings-push-jobs-stopped-filter')).toContainText('Only the installations a revoked key stopped');
  await expect(page.getByTestId(`push-job-${other.id}`)).toBeVisible();
  await expect(page.getByTestId(`push-job-${stoppedJob.id}`)).toHaveCount(0);
  expect(lists).toContain('revoked');
  await page.getByTestId('settings-push-jobs-stopped-filter').getByRole('link', { name: 'Show all installations' }).click();
  await expect(page.getByTestId(`push-job-${stoppedJob.id}`)).toBeVisible();
  await expect(page.getByTestId('settings-push-jobs-stopped-filter')).toHaveCount(0);
});

test('trusted host keys: Loading until the answer arrives - never "0 entries" before it', async ({ page }) => {
  let release: () => void = () => {};
  const answered = new Promise<void>((resolve) => { release = resolve; });
  const searches: string[] = [];
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys'), async (route) => {
    const search = new URL(route.request().url()).searchParams.get('search') ?? '';
    searches.push(search);
    if (search === '') await answered;
    return json(route, { total: search ? 0 : 1, keyTypes: ['ssh-ed25519'], rows: search ? [] : [hostKeyRow({})] });
  });
  await page.goto('/settings/discovery/host-keys');
  await expect(page.getByTestId('discovery-host-keys-loading')).toBeVisible();
  await expect(page.getByTestId('discovery-host-keys-count')).toHaveCount(0);
  await expect(page.getByTestId('discovery-host-keys-empty')).toHaveCount(0);
  release();
  await expect(page.getByTestId('discovery-host-keys-count')).toHaveText('1 entry');
  // another search: its own answer decides (no match), not the old rows
  await page.getByTestId('discovery-host-keys-search').fill('no-such-host');
  await expect(page.getByTestId('discovery-host-keys-empty')).toBeVisible();
  await expect(page.getByTestId('discovery-host-keys-count')).toHaveText('0 entries');
});

test('a push job shows that access was removed, or why not', async ({ page }) => {
  const removed = { ...job, status: 'succeeded', step: 'access_removed', access_removal: 'removed', access_error: null };
  const failed = { ...job, id: '00000000-0000-0000-0000-0000000000f4', status: 'succeeded', step: 'access_removal_failed',
    access_removal: 'failed', access_error: 'Access was not removed: SSH key login to srv-02 was refused' };
  await page.route((url) => url.pathname.endsWith('/client-push/jobs'), (route) => json(route, { jobs: [removed, failed] }));
  await page.goto('/settings/discovery/push');
  await expect(page.getByTestId(`push-state-${removed.id}`).getByTestId('push-access')).toHaveText('Access removed: the key line is gone from the target');
  await expect(page.getByTestId(`push-state-${failed.id}`).getByTestId('push-access')).toHaveText(failed.access_error);
});

test('discovery has its own permission: settings and nodes rights do not show it, discovery:read does', async ({ page }) => {
  let permissions = ['nodes:read', 'nodes:write', 'settings:read', 'settings:write'];
  const viewer = { ...user, is_superuser: false, roles: ['viewer'] };
  await page.route((url) => url.pathname.endsWith('/api/v1/auth/me'), (route) => json(route, viewer));
  await page.route((url) => url.pathname.endsWith('/api/v1/auth/permissions'), (route) => json(route, { permissions }));
  await page.goto('/settings');
  await expect(page.locator('a[href="/settings/retention"]')).toBeVisible();
  await expect(page.locator('a[href="/nodes"]').first()).toBeAttached();
  await expect(page.locator('a[href="/discovered"]')).toHaveCount(0);
  await expect(page.locator('a[href="/settings/discovery"]')).toHaveCount(0);
  permissions = ['discovery:read'];
  await page.reload();
  await expect(page.locator('a[href="/settings/discovery"]')).toBeVisible();
  await expect(page.locator('a[href="/discovered"]').first()).toBeAttached();
});

test('discovered: Export CSV downloads every row with the list filters, a failure says why', async ({ page }) => {
  const asked: string[] = [];
  let fail = false;
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered/export'), (route) => {
    asked.push(new URL(route.request().url()).search);
    return fail ? route.fulfill({ status: 403, json: { detail: 'Permission denied: requires discovery:read' } })
      : route.fulfill({ status: 200, body: '\uFEFFkey,origin\r\nhost:1,host\r\n',
        headers: { 'Content-Type': 'text/csv; charset=utf-8', 'Content-Disposition': 'attachment; filename=discovered-20261216-1200.csv' } });
  });
  await page.goto('/discovered?source=probe&kind=printer');
  const download = page.waitForEvent('download');
  await page.getByTestId('discovered-export').click();
  expect((await download).suggestedFilename()).toBe('discovered-20261216-1200.csv');
  // the export has the list's view too (a source filter opens "All")
  expect(asked[0]).toBe('?view=all&source=probe&device_type=printer');
  fail = true;
  await page.getByTestId('discovered-export').click();
  await expect(page.getByRole('alert').filter({ hasText: 'Export failed' })).toContainText('requires discovery:read');
});

test('discovery settings: interfaces to skip are listed one per line and saved as a list', async ({ page }) => {
  await page.goto('/settings/discovery/neighbors');
  const block = page.getByTestId('discovery-neighbor-settings');
  const field = block.getByLabel('Patterns, one per line');
  await expect(field).toHaveValue('docker0\nbr-*');
  await field.fill('docker0\n\nLAB-*\n');
  await block.getByRole('button', { name: 'Save patterns' }).click();
  await expect(block.getByRole('status')).toContainText('agents use the patterns from their next report');
  expect(neighborSaved).toEqual({ skipInterfaces: ['docker0', 'LAB-*'] });
  await block.getByRole('button', { name: 'Use the defaults' }).click();
  await expect.poll(() => neighborSaved).toEqual({ skipInterfaces: ['docker0', 'br-*', 'veth*'] });
});

test('discovered: one device seen by AD and a neighbor, and an old computer account on its address', async ({ page }) => {
  const node = '00000000-0000-0000-0000-00000000aa01';
  const newPc = { ...row, key: 'host:00000000-0000-0000-0000-0000000000f6', id: '00000000-0000-0000-0000-0000000000f6', push: null,
    hostname: 'NEW-PC', fqdn: 'new-pc.example.com', ip: '10.0.0.50', addresses: ['10.0.0.50'], mac: '02a700000050', vendor: null,
    os_name: 'Windows 11 Enterprise', sources: ['ad', 'neighbor'],
    alsoKnownAs: ['old-pc.example.com'], conflict: { ip: '10.0.0.50', count: 1, others: [{ id: '00000000-0000-0000-0000-0000000000f7', name: 'OLD-PC' }] },
    linked: [{ source: 'ad', id: '00000000-0000-0000-0000-0000000000f6', ip: '10.0.0.50', mac: null, lastSeen: '2026-12-16T08:00:00Z', ptr: null,
               interface: null, reportingNodeId: null, reportingNode: null, service: null, banner: null },
             { source: 'neighbor', id: '00000000-0000-0000-0000-0000000000f8', ip: '10.0.0.50', mac: '02a700000050',
               lastSeen: '2026-12-16T08:00:00Z', ptr: 'old-pc.example.com', interface: 'Ethernet', reportingNodeId: node,
               reportingNode: 'SRV-01', service: null, banner: null }] };
  const oldPc = { ...newPc, key: 'host:00000000-0000-0000-0000-0000000000f7', id: '00000000-0000-0000-0000-0000000000f7', hostname: 'OLD-PC', addresses: [], mac: null,
    fqdn: 'old-pc.example.com', ip: null, os_name: 'Windows 7 Professional', sources: ['ad'], alsoKnownAs: [], last_logon: '2026-09-21T08:00:00Z',
    conflict: { ip: '10.0.0.50', owner: { kind: 'ad', id: newPc.id, name: 'NEW-PC' } }, linked: [] };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [newPc, oldPc], total: 2 }));
  await page.goto('/discovered');
  const merged = page.getByTestId(`discovered-row-${newPc.key}`);
  await expect(merged.getByTestId('discovered-source-badge')).toHaveText(['AD', 'Neighbor']);
  await expect(merged.getByTestId('discovered-aka')).toHaveText('also known as old-pc.example.com (reverse DNS)');
  // only what the other columns do not show: the address and the MAC are in IP / MAC, the methods in Seen
  await expect(merged.getByTestId('discovered-linked')).toHaveText('seen by SRV-01 (Ethernet)');
  await expect(merged.getByTestId('discovered-address-cell')).toHaveText(/^10\.0\.0\.5002:a7:00:00:00:50/);
  await expect(merged.getByTestId('discovered-linked').getByRole('link')).toHaveAttribute('href', `/nodes/${node}`);
  await expect(merged.getByTestId('discovered-conflict-others')).toContainText('1 other computer account points to 10.0.0.50 too: OLD-PC');
  await expect(merged.getByTestId('discovered-conflict-others').getByRole('link')).toHaveAttribute('href', `/discovered?row=${oldPc.id}`);
  const old = page.getByTestId(`discovered-row-${oldPc.key}`);
  await expect(old.getByTestId('discovered-conflict-owner')).toHaveText(
    /^Its DNS name points to 10\.0\.0\.50, the address of NEW-PC - probably an old computer account \(last logon .*\)$/);
  await expect(old.getByTestId('discovered-conflict-owner').getByRole('link')).toHaveAttribute('href', `/discovered?row=${newPc.id}`);
});

test('discovered: a failover cluster name keeps its floating address, currently on the node that holds it', async ({ page }) => {
  const node1 = '00000000-0000-0000-0000-00000000aa01';
  const cno = { ...row, key: 'host:00000000-0000-0000-0000-0000000000c1', id: '00000000-0000-0000-0000-0000000000c1', push: null,
    kind: 'cluster', hostname: 'CLU-01', fqdn: 'clu-01.example.com', ip: '10.0.0.25', mac: null, sources: ['ad'], alsoKnownAs: [],
    conflict: null, linked: [], stale_reasons: [],
    clusterHosts: [{ ip: '10.0.0.25', node: { id: node1, name: 'SRV-01' } }, { ip: '10.0.1.25', node: null }] };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [cno], total: 1 }));
  await page.goto('/discovered');
  const cluster = page.getByTestId(`discovered-row-${cno.key}`);
  await expect(cluster.getByTestId('discovered-cluster-host')).toHaveText([
    'Cluster address 10.0.0.25, currently on SRV-01', 'Cluster address 10.0.1.25 - no agent reports it now']);
  await expect(cluster.getByTestId('discovered-cluster-host').first().getByRole('link')).toHaveAttribute('href', `/nodes/${node1}`);
  await expect(cluster.getByTestId('discovered-conflict-owner')).toHaveCount(0);
});

test('discovered: a notebook on two networks is one row, also at the address its PTR record gives', async ({ page }) => {
  const nb = { ...row, key: 'host:00000000-0000-0000-0000-0000000000c3', id: '00000000-0000-0000-0000-0000000000c3', push: null,
    hostname: 'NB-01', fqdn: 'nb-01.example.com', ip: '10.0.5.63', mac: null, sources: ['ad', 'neighbor'], alsoKnownAs: [],
    alsoAt: ['10.0.0.63'], conflict: null, linked: [] };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [nb], total: 1 }));
  await page.goto('/discovered');
  await expect(page.getByTestId(`discovered-row-${nb.key}`).getByTestId('discovered-also-at')).toHaveText('also at 10.0.0.63 (reverse DNS)');
});

test('discovered: the summary line counts are the views, Needs action is grouped by kind, stale rows say why', async ({ page }) => {
  const asked: string[] = [];
  const windows = { ...row, key: 'host:00000000-0000-0000-0000-0000000000a5', id: '00000000-0000-0000-0000-0000000000a5', push: null,
    kind: 'windows', hostname: 'PC-0101', fqdn: 'pc-0101.example.com', os_name: 'Windows 11 Enterprise', disabled: false, stale_reasons: [] };
  const unknown = { ...windows, key: 'host:00000000-0000-0000-0000-0000000000a6', id: '00000000-0000-0000-0000-0000000000a6', kind: 'unknown',
    hostname: null, fqdn: null, os_name: null, source: 'neighbor', sources: ['neighbor'], ip: '10.0.0.66', classification: null };
  const old = { ...windows, key: 'host:00000000-0000-0000-0000-0000000000a7', id: '00000000-0000-0000-0000-0000000000a7', hostname: 'OLD-PC',
    fqdn: 'old-pc.example.com', os_name: 'Windows 7 Professional', disabled: true, stale: true, stale_reasons: ['taken_over', 'os_eol', 'disabled'] };
  const cluster = { ...windows, key: 'host:00000000-0000-0000-0000-0000000000a8', id: '00000000-0000-0000-0000-0000000000a8', kind: 'cluster',
    hostname: 'CLU-01', fqdn: 'clu-01.example.com', clusterId: '00000000-0000-0000-0000-00000000c105' };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered/summary'), (route) => json(route, {
    views: { needs_action: 2, install: 1, unknown: 1, stale: 1, disabled: 1, cluster: 1, ignored: 0, all: 4 },
    staleReasons: { no_logon: 0, taken_over: 1, os_eol: 1, disabled: 1 } }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => {
    const view = new URL(route.request().url()).searchParams.get('view');
    asked.push(view ?? '');
    const rows = view === 'stale' ? [old] : view === 'cluster' ? [cluster] : [windows, unknown];
    return json(route, { rows, total: rows.length });
  });
  await page.goto('/discovered');
  await expect(page.getByTestId('discovered-summary')).toContainText(
    'Needs action: 2(install candidates: 1, unknown: 1)·Install requested: 0Unmanaged: 0Not seen recently: 0·Probably stale: 1Disabled in AD: 1Cluster names: 1·Ignored: 0All: 4');
  await expect(page.getByTestId('discovered-view-needs_action')).toHaveAttribute('aria-pressed', 'true');
  expect(asked[0]).toBe('needs_action');
  // install candidates first, then unknown - each kind under its own heading
  await expect(page.getByTestId('discovered-group')).toHaveText(['Windows', 'Unknown']);
  await page.getByTestId('discovered-view-stale').click();
  await expect(page).toHaveURL(/\/discovered\?view=stale$/);
  const stale = page.getByTestId(`discovered-row-${old.key}`);
  await expect(stale.getByTestId('discovered-disabled')).toHaveText('disabled in AD');
  await expect(stale.getByTestId('discovered-stale')).toContainText(
    "Probably stale: its DNS name points to another computer's address, its OS is out of support, disabled in AD.");
  await stale.getByRole('button', { name: 'Review in AD' }).click();
  await expect(stale.getByTestId('discovered-review')).toContainText('Octofleet never changes AD or DNS');
  await expect(stale.getByTestId('discovered-review')).toContainText('replace its extra A record with a CNAME');
  // no install on a disabled account or a cluster name
  await expect(stale.getByRole('button', { name: 'Install agent' })).toHaveCount(0);
  await page.getByTestId('discovered-view-cluster').click();
  await expect(page.getByTestId(`discovered-row-${cluster.key}`).getByTestId('discovered-cluster').getByRole('link'))
    .toHaveAttribute('href', `/clusters/${cluster.clusterId}`);
  // the old checkbox links open their views
  await page.goto('/discovered?stale=1');
  await expect(page.getByTestId('discovered-view-stale')).toHaveAttribute('aria-pressed', 'true');
});

test('discovered: the actions per kind - Windows install command, Linux push needs, unmanaged, set kind, bulk', async ({ page }) => {
  const base = { ...row, push: null, disabled: false, stale_reasons: [], installRequest: null, unmanaged: false, unmanagedBy: null,
    kindSet: null, sources: ['ad'] };
  const windows = { ...base, key: 'host:00000000-0000-0000-0000-0000000000b1', id: '00000000-0000-0000-0000-0000000000b1', kind: 'windows',
    hostname: 'PC-0101', fqdn: 'pc-0101.example.com', os_name: 'Windows 11 Enterprise', eol: null, classification: null };
  const linux = { ...base, key: 'host:00000000-0000-0000-0000-0000000000b2', id: '00000000-0000-0000-0000-0000000000b2' };
  const sw = { ...base, key: 'host:00000000-0000-0000-0000-0000000000b3', id: '00000000-0000-0000-0000-0000000000b3', kind: 'switch',
    hostname: null, fqdn: null, os_name: null, source: 'neighbor', sources: ['neighbor'], ip: '10.0.0.2', eol: null, classification: null };
  const requested = { ...windows, key: 'host:00000000-0000-0000-0000-0000000000b4', id: '00000000-0000-0000-0000-0000000000b4',
    hostname: 'PC-0102', fqdn: 'pc-0102.example.com', installRequest: { at: '2026-12-01T08:00:00Z', by: 'admin', pending: false } };
  let issued = 0;
  let bulk: { keys: string[]; action: string; kind?: string } | null = null;
  let unmanaged: unknown = null;
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) =>
    json(route, { rows: [windows, linux, sw, requested], total: 4 }));
  await page.route((url) => url.pathname.endsWith('/install-request'), (route) => {
    issued += 1;
    return json(route, { installCommand: "$env:OCTOFLEET_ENROLL_TOKEN='synthetic'; irm 'https://octofleet.example.com/x' | iex",
      linuxCommand: 'curl ...', expiresAt: '2026-12-17T12:00:00Z', maxUses: 1, waitDays: 7 });
  });
  await page.route((url) => url.pathname.endsWith('/unmanaged'), (route) => { unmanaged = route.request().postDataJSON(); return json(route, {}); });
  await page.route((url) => url.pathname.endsWith('/discovered/bulk'), (route) => {
    bulk = route.request().postDataJSON();
    return json(route, { changed: 2 });
  });
  await page.goto('/discovered');
  // Windows: the one-liner with a one-use token, and the ways for many computers; never a Windows push
  const win = page.getByTestId(`discovered-row-${windows.key}`);
  await win.getByRole('button', { name: 'Install agent' }).click();
  await expect(win.getByTestId('discovered-install-panel')).toContainText('one use, valid 24 hours');
  await expect(win.getByRole('link', { name: 'deployment guides' })).toHaveAttribute('href', /installer\/README\.md#deployment$/);
  await win.getByRole('button', { name: 'Create install command' }).click();
  await expect(win.getByTestId('discovered-install-command')).toContainText('OCTOFLEET_ENROLL_TOKEN');
  await expect(win.getByTestId('discovered-install-panel')).toContainText('at most 7 days');
  expect(issued).toBe(1);
  await expect(page.getByTestId(`discovered-row-${requested.key}`).getByTestId('discovered-install-requested'))
    .toContainText('Not installed yet (requested by admin on');
  // Linux without an SSH account: what push needs, inline
  const needs = page.getByTestId(`discovered-row-${linux.key}`).getByTestId('discovered-push-needs');
  await expect(needs).toContainText('No installation account yetAdd an account - What it needs');
  await expect(needs).toHaveAttribute('title', /sudo -n/);
  // a network device: keep it as unmanaged
  await page.getByTestId(`discovered-row-${sw.key}`).getByRole('button', { name: 'Keep unmanaged' }).click();
  await expect.poll(() => unmanaged).toEqual({ unmanaged: true });
  // bulk: choose two rows, set their kind
  await page.getByRole('checkbox', { name: 'Choose pc-0101.example.com' }).check();
  await page.getByRole('checkbox', { name: 'Choose 10.0.0.2' }).check();
  await expect(page.getByTestId('discovered-bulk')).toContainText('2 chosen');
  await page.getByTestId('discovered-bulk-kind').selectOption('switch');
  await expect.poll(() => bulk).toEqual({ keys: [windows.key, sw.key], action: 'kind', kind: 'switch' });
  await expect(page.getByTestId('discovered-bulk')).toHaveCount(0);
});

test('devices no longer found: the row says since when and why, the summary shows the settings, Settings saves them', async ({ page }) => {
  let saved: unknown = null;
  const missed = { ...row, key: 'host:00000000-0000-0000-0000-0000000000c1', id: '00000000-0000-0000-0000-0000000000c1', source: 'probe',
    sources: ['probe'], push: null, misses: 3, not_seen: true, disabled: false, stale_reasons: [], installRequest: null, unmanaged: false,
    unmanagedBy: null, kindSet: null, last_seen: '2026-12-01T08:00:00Z' };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [missed], total: 1 }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered/summary'), (route) => json(route, {
    views: { needs_action: 0, not_seen: 1, all: 1 }, staleReasons: {}, missSettings: { misses: 3, neighborDays: 7, removeAfter: null } }));
  await page.route((url) => url.pathname.endsWith('/discovery/miss-settings'), (route) => {
    if (route.request().method() === 'PUT') { saved = route.request().postDataJSON(); return json(route, saved); }
    return json(route, { misses: 3, neighborDays: 7, removeAfter: null });
  });
  await page.goto('/discovered?view=not_seen');
  const cell = page.getByTestId(`discovered-row-${missed.key}`);
  await expect(cell.getByTestId('discovered-missed')).toHaveText(/^Not seen since .+ \(missed 3 probes\)\.$/);
  await expect(cell.getByRole('button', { name: 'Install agent' })).toHaveCount(0);
  await expect(page.getByTestId('discovered-view-not_seen')).toHaveText('Not seen recently: 1');
  // the explanation is a popover behind an info button, reached by keyboard; nothing inline in the summary line
  await expect(page.getByTestId('discovered-summary')).not.toContainText('missed probes');
  const info = page.getByTestId('discovered-miss-info');
  await info.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByTestId('discovered-miss-settings')).toContainText(
    'Not seen recently after 3 missed probes or 7 days without a neighbor report. Never removed for misses.');
  await page.keyboard.press('Escape');
  await expect(page.getByTestId('discovered-miss-settings')).toHaveCount(0);
  await expect(info).toBeFocused();
  await info.click();
  await page.getByTestId('discovered-miss-settings').getByRole('link').click();
  await expect(page).toHaveURL(/\/settings\/discovery\/rules#discovery-misses$/);
  const block = page.getByTestId('discovery-miss-settings');
  await block.getByLabel('Missed probes before "not seen recently"').fill('5');
  await block.getByLabel(/Remove probe and neighbor rows/).check();
  await block.getByLabel('Remove after misses').fill('12');
  await block.getByRole('button', { name: 'Save' }).click();
  await expect.poll(() => saved).toEqual({ misses: 5, neighborDays: 7, removeAfter: 12 });
  await expect(page.getByTestId('discovery-miss-current')).toHaveText(
    'Not seen recently after 5 missed probes or 7 days without a neighbor report. Removed after 12 misses.');
});

test('end-of-life page: the admin dates with search and a product filter, back to Discovery settings', async ({ page }) => {
  await page.goto('/settings/discovery/eol');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('End-of-life dates set by an admin');
  // the back link (with its arrow) above the title, besides the breadcrumb
  await expect(page.getByRole('link', { name: 'Discovery settings' }).filter({ has: page.locator('svg') })).toHaveAttribute('href', '/settings/discovery');
  await expect(page.getByTestId('discovery-eol-override-ubuntu-16.04')).toContainText('Example contract');
  await page.getByLabel('Product', { exact: true }).first().selectOption('debian').catch(() => undefined);
  await page.getByTestId('discovery-eol-search').fill('nothing like this');
  await expect(page.getByTestId('discovery-eol-override-ubuntu-16.04')).toHaveCount(0);
});


test('discovered: the confidence opens by keyboard, says what it means, names the deciding rule; kinds are written out', async ({ page }) => {
  const bmc = { ...row, push: null, kind: 'bmc', kind_confidence: 'medium', eol: null, classification: { kind: 'bmc', confidence: 'medium', by: 'rules',
    os: null, evidence: [{ type: 'oui_vendor', value: 'Example Servers Inc.', rules: [{ name: 'BMC vendor: Example Servers', kind: 'bmc', origin: 'shipped' }] }] } };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [bmc], total: 1 }));
  await page.goto('/discovered');
  const cell = page.getByTestId(`discovered-row-${row.key}`).getByTestId('discovered-kind-cell');
  await expect(cell.getByTestId('discovered-kind-hint')).toHaveText('server management board: iDRAC, iLO, IPMI');
  // the legend is one collapsed line
  const legend = page.getByTestId('discovered-confidence-legend');
  await expect(legend).not.toHaveAttribute('open', '');
  await expect(legend.locator('summary')).toHaveText('What do high, medium and low mean?');
  // keyboard: focus, Enter opens, the deciding rule with its evidence, Escape closes and gives the focus back
  const button = cell.getByRole('button', { name: /^Confidence medium/ });
  await button.focus();
  await page.keyboard.press('Enter');
  const info = cell.getByTestId('discovered-confidence-info');
  await expect(info).toBeVisible();
  await expect(button).toHaveAttribute('aria-expanded', 'true');
  await expect(info).toContainText('BMC - server management board: iDRAC, iLO, IPMI');
  await expect(info).toContainText('Medium: a moderate clue - for example the MAC vendor.');
  await expect(info.getByTestId('discovered-confidence-rules')).toHaveText('BMC vendor: Example Servers - MAC vendor: Example Servers Inc.');
  await expect(info.getByRole('link', { name: 'Add rule from this' })).toHaveAttribute('href', /\/settings\/discovery\/rules\?add=1&row=/);
  await expect(info.getByRole('link', { name: 'What the levels mean' })).toHaveAttribute('href', '#discovered-confidence-legend');
  await page.keyboard.press('Tab');  // into the box: its links are reachable
  await page.keyboard.press('Escape');
  await expect(info).toHaveCount(0);
  await expect(button).toBeFocused();
});

test('discovered: a DC skipped while another answered is one amber line, red only when no DC answered', async ({ page }) => {
  const src = '00000000-0000-0000-0000-0000000000a9';
  const handshake = 'dc-01.example.com:636 closed the TLS handshake - the server has no certificate for LDAPS (a domain controller needs one)';
  let sourceOk = true;
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/status'), (route) => json(route, { methods: [
    { method: `ad:${src}`, sourceId: src, name: 'Example', lastRunAt: '2026-12-16T10:00:00Z', lastOkAt: '2026-12-16T10:00:00Z', ok: sourceOk,
      counts: { computers: 58, full: true, dc: 'dc-02.example.com' }, lastError: sourceOk ? null : 'no domain controller answered',
      lastErrorAt: null, failures: sourceOk ? 0 : 1 },
    { method: `addc:${src}:dc-01.example.com`, sourceId: src, name: 'Example', dc: 'dc-01.example.com', lastRunAt: '2026-12-16T10:00:00Z',
      lastOkAt: null, ok: false, counts: {}, lastError: handshake, lastErrorAt: '2026-12-16T10:00:00Z', failures: 1 }] }));
  await page.goto('/discovered');
  const failures = page.getByTestId('discovered-method-failures');
  await expect(failures.getByTestId('discovered-dc-skipped')).toHaveText(
    '1 domain controller skipped - no LDAPS certificate; see Settings -> Discovery');
  // the amber count is a link to its source on the AD page
  await expect(failures.getByTestId('discovered-dc-skipped').getByRole('link')).toHaveAttribute('href', `/settings/discovery/ad?source=${src}`);
  await expect(failures.getByRole('alert')).toHaveCount(0);
  await expect(failures).not.toContainText('closed the TLS handshake');
  sourceOk = false;
  await page.reload();
  await expect(failures.getByRole('alert')).toHaveText('AD source Example: last run failed - see Settings -> Discovery');
  await expect(failures.getByTestId('discovered-dc-skipped')).toHaveCount(0);
});

test('discovery status: a skipped domain controller has a line of its own under its source, the source says what changed', async ({ page }) => {
  const src = '00000000-0000-0000-0000-0000000000a9';
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/status'), (route) => json(route, { methods: [
    { method: `ad:${src}`, sourceId: src, name: 'Example', lastRunAt: '2026-12-16T10:00:00Z', lastOkAt: '2026-12-16T10:00:00Z', ok: true,
      counts: { computers: 58, full: true, dc: 'dc-02.example.com', new: 3, removed: 1, skipped: ['dc-01.example.com'] },
      lastError: null, lastErrorAt: null, failures: 0 },
    { method: `addc:${src}:dc-01.example.com`, sourceId: src, name: 'Example', dc: 'dc-01.example.com', lastRunAt: '2026-12-16T10:00:00Z',
      lastOkAt: null, ok: false, counts: {}, lastError: 'port 636 is closed', lastErrorAt: '2026-12-16T10:00:00Z', failures: 3 }] }));
  await page.goto('/settings/discovery/ad');
  // the result in one line, the skipped DC on expand
  const result = page.getByTestId(`discovery-status-ad:${src}`);
  await expect(result.locator('summary')).toContainText('58 computers (full scan) from dc-02.example.com - 3 new, 1 removed');
  await expect(result.getByText('skipped: dc-01.example.com')).toBeHidden();
  await result.locator('summary').click();
  await expect(result.getByText('skipped: dc-01.example.com')).toBeVisible();
  const dc = page.getByTestId(`discovery-status-addc:${src}:dc-01.example.com`);
  await expect(dc).toContainText('Domain controller dc-01.example.com (AD source Example)');
  await expect(dc).toContainText('port 636 is closed');
});

/** Round 3 rows: a Windows PC with its OU, a Linux server at several IPv4 and IPv6 addresses, a switch, an unknown
 * device known only by a long IPv6 address, and a computer that may be an appliance PC */
const r3 = (n: string, extra: object) => ({ ...row, key: `host:00000000-0000-0000-0000-00000003${n}`, id: `00000000-0000-0000-0000-00000003${n}`,
  push: null, disabled: false, stale_reasons: [], installRequest: null, unmanaged: false, unmanagedBy: null, kindSet: null, linked: [],
  alsoKnownAs: [], conflict: null, ...extra });
const LONG_V6 = '2001:db8:1234:5678:9abc:def0:1234:5678';
const r3Rows = [
  r3('0001', { kind: 'windows', hostname: 'PC-0101', fqdn: 'pc-0101.example.com', os_name: 'Windows 11 Enterprise', classification: null, eol: null,
    ou: 'CN=PC-0101,OU=Workstations,OU=Units,DC=example,DC=com', ip: '10.0.0.101', addresses: ['10.0.0.101'], mac: null, vendor: null, sources: ['ad'] }),
  r3('0002', { kind: 'linux', ip: '10.0.0.21', addresses: ['10.0.0.21', '2001:db8::21', '10.0.1.21', LONG_V6], ou: null, source: 'neighbor',
    sources: ['neighbor', 'probe'], vendor: { vendor: 'Example Networks Inc.' } }),
  r3('0003', { kind: 'switch', hostname: null, fqdn: null, os_name: null, ip: '10.0.0.2', addresses: ['10.0.0.2'], mac: '02a700000302', ou: null,
    classification: null, eol: null, source: 'neighbor', sources: ['neighbor'], vendor: null }),
  r3('0004', { kind: 'unknown', hostname: null, fqdn: null, os_name: null, ip: LONG_V6, addresses: [LONG_V6], mac: '02a700000304', ou: null,
    classification: null, eol: null, source: 'neighbor', sources: ['neighbor'], vendor: { local: true } }),
  r3('0005', { kind: 'computer', hostname: 'KIOSK-01', fqdn: 'kiosk-01.example.com', os_name: null, ip: '10.0.0.105', addresses: ['10.0.0.105'],
    mac: null, vendor: null, ou: null, classification: null, eol: null, sources: ['ad'] }),
];

/** the text of an element line by line, as the browser broke it */
const linesOf = (element: Element) => {
  const out: string[] = [];
  let top: number | null = null;
  const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    for (let i = 0; i < node.textContent!.length; i += 1) {
      const range = document.createRange();
      range.setStart(node, i);
      range.setEnd(node, i + 1);
      const at = Math.round(range.getBoundingClientRect().top);
      if (top === null || at > top + 2) { out.push(''); top = at; }
      out[out.length - 1] += node.textContent![i];
    }
  }
  return out;
};

test('discovered: IP / MAC is bounded - a full IPv6 address wraps after a ":" group, never cut; first of each family, "+N more"', async ({ page }) => {
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: r3Rows, total: r3Rows.length }));
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto('/discovered');
  const server = page.getByTestId(`discovered-row-${r3Rows[1].key}`).getByTestId('discovered-address-cell');
  await expect(server.getByTestId('discovered-address')).toHaveText(['10.0.0.21', '2001:db8::21']);
  const more = server.getByTestId('discovered-address-more');
  await expect(more).toHaveText('+2 more');
  await expect(more).toHaveAttribute('title', ['10.0.0.21', '2001:db8::21', '10.0.1.21', LONG_V6].join('\n'));
  await more.focus();
  await page.keyboard.press('Enter');
  await expect(server.getByTestId('discovered-address')).toHaveText(['10.0.0.21', '2001:db8::21', '10.0.1.21', LONG_V6]);
  await expect(more).toHaveAttribute('aria-expanded', 'true');
  // the longest IPv6 address: two lines, the first ends with ":", nothing cut off; the column stays 10.5 rem
  const cell = page.getByTestId(`discovered-row-${r3Rows[3].key}`).getByTestId('discovered-address-cell');
  const lines = await cell.getByTestId('discovered-address').evaluate(linesOf);
  expect(lines.join('')).toBe(LONG_V6);
  expect(lines).toHaveLength(2);
  expect(lines[0].endsWith(':')).toBe(true);
  expect(await cell.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
  expect((await cell.boundingBox())!.width).toBeLessThanOrEqual(10.5 * 16 + 1);
  await expect(cell.getByTestId('discovered-mac')).toHaveText('02:a7:00:00:03:04');
  // the same address as the device's name wraps inside the device cell
  const name = page.getByTestId(`discovered-row-${r3Rows[3].key}`).locator('td').nth(1);
  expect(await name.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
  // no OU column: the OU path is a grey line under an AD row's name; when it was first seen is on hover
  await expect(page.getByRole('columnheader', { name: 'OU', exact: true })).toHaveCount(0);
  const pc = page.getByTestId(`discovered-row-${r3Rows[0].key}`);
  await expect(pc.getByTestId('discovered-ou')).toHaveText('Units/Workstations');
  await expect(pc.getByTestId('discovered-last-seen')).toHaveAttribute('title', /^first /);
  await expect(pc).not.toContainText('first ');
});

test('discovered: every row has the same actions - one primary button and "..." in the same place; the menu works by keyboard', async ({ page }) => {
  const unmanaged: string[] = [];
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: r3Rows, total: r3Rows.length }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/credentials'), (route) => json(route, { credentials: [] }));
  await page.route((url) => url.pathname.endsWith('/unmanaged'), (route) => { unmanaged.push(new URL(route.request().url()).pathname); return json(route, {}); });
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto('/discovered');
  const rowOf = (index: number) => page.getByTestId(`discovered-row-${r3Rows[index].key}`);
  // agent-capable: Install agent (a Linux row without an installation account: disabled, what it needs under it);
  // agent-less: Keep unmanaged; unknown: Set kind
  await expect(rowOf(0).getByTestId('discovered-primary')).toHaveText('Install agent');
  await expect(rowOf(1).getByTestId('discovered-primary').getByRole('button')).toBeDisabled();
  await expect(rowOf(2).getByTestId('discovered-primary')).toHaveText('Keep unmanaged');
  await expect(rowOf(3).getByTestId('discovered-primary')).toHaveText('Set kind');
  // the same place and width on every row
  const slots = await Promise.all(r3Rows.map(async (_, index) => ({ primary: (await rowOf(index).getByTestId('discovered-primary').boundingBox())!,
    more: (await rowOf(index).getByTestId('discovered-more').boundingBox())! })));
  for (const slot of slots) {
    expect(Math.round(slot.primary.x)).toBe(Math.round(slots[0].primary.x));
    expect(Math.round(slot.primary.width)).toBe(Math.round(slots[0].primary.width));
    expect(Math.round(slot.more.x)).toBe(Math.round(slots[0].more.x));
    expect(slot.primary.height).toBeLessThan(40);  // one line
  }
  // the rest is in "...", by keyboard: Enter opens it on its first item, Escape closes it and gives the focus back
  const more = rowOf(4).getByRole('button', { name: 'More actions for kiosk-01.example.com' });
  await more.focus();
  await page.keyboard.press('Enter');
  const menu = page.getByTestId('discovered-menu');
  await expect(menu.getByRole('menuitem')).toHaveText(['Keep as unmanaged device', 'Set kind', 'Ignore', 'Ignore similar']);
  await expect(menu.getByRole('menuitem').first()).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);
  await expect(more).toBeFocused();
  // a computer can be kept unmanaged too (an appliance PC)
  await page.keyboard.press('Enter');
  await page.keyboard.press('Enter');
  await expect.poll(() => unmanaged).toEqual([`/api/v1/discovered/host/${r3Rows[4].id}/unmanaged`]);
  // 1024 px (menu open): the same rows fit without sideways scrolling, the OS is a line in the kind cell
  await page.setViewportSize({ width: 1024, height: 800 });
  await expect(page.getByRole('columnheader', { name: 'Operating system', exact: true })).toHaveCount(0);
  await expect(rowOf(0).getByTestId('discovered-os-text')).toHaveText('Windows 11 Enterprise');
  expect(await page.locator('main').evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
  // read-only: no buttons and no menus, the same columns
  await page.route((url) => url.pathname.endsWith('/api/v1/auth/me'), (route) => json(route, { ...user, is_superuser: false, roles: ['viewer'] }));
  await page.route((url) => url.pathname.endsWith('/api/v1/auth/permissions'), (route) => json(route, { permissions: ['discovery:read'] }));
  await page.reload();
  await expect(rowOf(0)).toBeVisible();
  await expect(page.getByTestId('discovered-more')).toHaveCount(0);
  await expect(page.getByTestId('discovered-actions').getByRole('button')).toHaveCount(0);
});

test('discovered: no scroll box of its own - header and kind groups stick while the page scrolls; 200 rows, then "Load more"; fits 1920, 1280, 1024 px', async ({ page }) => {
  const asked: string[] = [];
  const many = Array.from({ length: 450 }, (_, index) => r3(index.toString(16).padStart(4, '0'), {
    kind: index < 150 ? 'windows' : 'linux', hostname: `PC-${index}`, fqdn: `pc-${index}.example.com`, ip: `10.0.${index >> 8}.${index & 255}`,
    addresses: [`10.0.${index >> 8}.${index & 255}`], mac: null, vendor: null, ou: null, classification: null, eol: null, sources: ['ad'] }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => {
    const query = new URL(route.request().url()).searchParams;
    const offset = Number(query.get('offset')); const limit = Number(query.get('limit'));
    asked.push(`${offset}+${limit}`);
    return json(route, { rows: many.slice(offset, offset + limit), total: many.length });
  });
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto('/discovered');
  const rows = page.locator('[data-testid^="discovered-row-"]');
  await expect(rows).toHaveCount(200);
  await expect(page.getByTestId('discovered-count')).toHaveText('200 of 450 devices shown');
  await page.getByRole('button', { name: 'Load 200 more' }).click();
  await expect(rows).toHaveCount(400);
  await page.getByRole('button', { name: 'Load 50 more' }).click();
  await expect(rows).toHaveCount(450);
  await expect(page.getByTestId('discovered-count')).toHaveText('450 devices');
  await expect(page.getByTestId('discovered-load-more')).toHaveCount(0);
  expect([...new Set(asked)]).toEqual(['0+200', '200+200', '400+200']);  // never more than 200 rows per request
  // the page scrolls, not a box in it
  expect(await page.locator('[data-slot="table-container"]').evaluate((element) => getComputedStyle(element).overflowX)).toBe('visible');
  const main = page.locator('main');
  const top = (await main.boundingBox())!.y;
  const header = page.getByRole('columnheader', { name: 'Device' });
  // in the middle of the Windows group: the header at the top, the group's header right under it
  await rows.nth(100).scrollIntoViewIfNeeded();
  await main.evaluate((element) => element.scrollBy(0, 200));
  await expect.poll(async () => Math.round((await header.boundingBox())!.y)).toBe(Math.round(top));
  const groups = page.getByTestId('discovered-group').locator('td');
  const headerBottom = (await header.boundingBox())!.y + (await header.boundingBox())!.height;
  expect(Math.abs((await groups.first().boundingBox())!.y - headerBottom)).toBeLessThanOrEqual(1);
  // in the Linux group: its header has pushed Windows' away
  await rows.nth(300).scrollIntoViewIfNeeded();
  await main.evaluate((element) => element.scrollBy(0, 200));
  await expect.poll(async () => Math.round((await groups.nth(1).boundingBox())!.y)).toBe(Math.round(headerBottom));
  await expect(groups.nth(1)).toHaveText('Linux');
  // the whole table fits at each width: nothing scrolls sideways, the primary button is in view
  for (const width of [1920, 1280, 1024]) {
    await page.setViewportSize({ width, height: 900 });
    await main.evaluate((element) => element.scrollTo(0, 0));
    expect(await main.evaluate((element) => element.scrollWidth <= element.clientWidth), `${width} px`).toBe(true);
    await expect(rows.first().getByTestId('discovered-primary')).toBeInViewport();
  }
});

test('a job that was never approved reads "Expired: host key never approved"', async ({ page }) => {
  const expired = { ...job, status: 'failed', step: 'host_key_expired', error: 'Expired: the host key was never approved' };
  await page.route((url) => url.pathname.endsWith('/client-push/jobs'), (route) => json(route, { jobs: [expired] }));
  await page.goto('/settings/discovery/push');
  const state = page.getByTestId(`push-state-${job.id}`);
  await expect(state.getByTestId('push-state-text')).toHaveText('Expired: host key never approved');
  await expect(state.getByTestId('push-approve-host-key')).toHaveCount(0);
});

test('a failed install has one action: Check host keys after a refused key, Retry now otherwise; another account in "..."', async ({ page }) => {
  const refused = { ...row, push: { ...job, status: 'failed', step: 'host_key_mismatch', error: 'The host key does not match',
    trust_changed: false } };
  let current = refused;
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [current], total: 1 }));
  await page.route((url) => url.pathname.endsWith('/discovery/credentials'), (route) => json(route, { credentials: [sshAccount] }));
  const retried: string[] = [];
  await page.route((url) => url.pathname.endsWith('/retry'), (route) => {
    retried.push(new URL(route.request().url()).pathname);
    return json(route, { ok: true }, 202);
  });
  const queries: string[] = [];
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys'), (route) => {
    queries.push(new URL(route.request().url()).searchParams.get('search') ?? '');
    return json(route, { total: 0, keyTypes: [], rows: [] });
  });
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys/summary'), (route) =>
    json(route, { counts: { hand: 0, imported: 0, ca: 0, revoked: 0 }, total: 0, mismatchJobs: 1, mismatchDays: 7 }));
  await precheckOk(page);
  await page.goto('/discovered');
  const shown = page.getByTestId(`discovered-row-${row.key}`);
  const actions = shown.getByTestId('discovered-actions');
  // the state says what happened; the one button says what to do next - no Retry, no Install beside it
  await expect(shown.getByTestId(`push-state-${job.id}`).getByTestId('push-state-text')).toHaveText('Stopped: host key refused');
  await expect(actions.getByTestId('push-check-host-keys')).toHaveText(/^Check host keys/);
  await expect(actions.getByTestId('push-check-host-keys')).toHaveAttribute('href', '/settings/discovery/host-keys?search=srv-01.example.com');
  await expect(actions.getByRole('button', { name: 'Retry now' })).toHaveCount(0);
  await expect(actions.getByRole('button', { name: 'Install agent', exact: true })).toHaveCount(0);
  // a host key decision changed: Retry now is the one action
  current = { ...refused, push: { ...refused.push, trust_changed: true } };
  await page.reload();
  await expect(actions.getByTestId('push-check-host-keys')).toHaveCount(0);
  await expect(actions.getByRole('button', { name: 'Install agent', exact: true })).toHaveCount(0);
  await actions.getByRole('button', { name: 'Retry now' }).click();
  await expect.poll(() => retried).toEqual([`/api/v1/client-push/jobs/${job.id}/retry`]);
  // installing with another account is one click away, in "..."
  await actions.getByRole('button', { name: /More actions/ }).click();
  await page.getByTestId('discovered-menu-install').click();
  await expect(page.getByTestId('install-dialog').getByTestId('install-dialog-sentence'))
    .toHaveText('Installs the agent on srv-01.example.com as Linux install (octo-install).');
  await page.getByTestId('install-dialog').getByRole('button', { name: 'Cancel' }).first().click();
  await page.goto('/settings/discovery/host-keys?search=srv-01.example.com');
  await expect(page.getByTestId('discovery-host-keys-search')).toHaveValue('srv-01.example.com');
  await expect.poll(() => queries.at(-1)).toBe('srv-01.example.com');
});

test('an account Test that meets an unapproved host key offers the approval dialog, then goes on', async ({ page }) => {
  const keyAccount = { ...sshAccount, auth: 'key', keyFrom: ['192.0.2.4'], trustFirstUse: false };
  await page.route((url) => url.pathname.endsWith('/discovery/credentials'), (route) => json(route, { credentials: [keyAccount] }));
  const tests: unknown[] = [];
  await page.route((url) => url.pathname.endsWith(`/discovery/credentials/${keyAccount.id}/test`), (route) => {
    tests.push(route.request().postDataJSON());
    return json(route, tests.length === 1
      ? { ok: false, error: 'The SSH host key of srv-01.example.com has not been approved yet',
        hostKey: { target: 'srv-01.example.com', address: '10.0.0.21', fingerprint: 'SHA256:ExampleFingerprint' } }
      : { ok: true, address: '10.0.0.21', seenFrom: '192.0.2.4', seenFromAllowed: true, fromSet: true });
  });
  let approved: unknown = null;
  await page.route((url) => url.pathname.endsWith(`/discovery/credentials/${keyAccount.id}/approve-host-key`), (route) => {
    approved = route.request().postDataJSON();
    return json(route, { approved: true, fingerprint: 'SHA256:ExampleFingerprint' });
  });
  await page.goto('/settings/discovery/push');
  await page.getByLabel('Test against').fill('srv-01.example.com');
  await page.getByTestId(`discovery-account-${keyAccount.id}`).getByRole('button', { name: 'Test' }).click();
  await expect(page.getByTestId('discovery-ssh-test-result')).toContainText('has not been approved yet');
  const offer = page.getByTestId('discovery-ssh-test-host-key');
  await expect(offer).toContainText('The target presented the host key SHA256:ExampleFingerprint');
  await offer.getByTestId('discovery-ssh-test-approve').click();
  const dialog = page.getByTestId('push-host-key-dialog');
  await expect(dialog.getByRole('heading')).toHaveText('Approve the SSH host key of srv-01.example.com');
  // a disabled Approve looks disabled: grey, not a paler blue, and says not-allowed
  const approve = dialog.getByTestId('push-host-key-approve');
  await expect(approve).toBeDisabled();
  await expect(approve).toHaveCSS('cursor', 'not-allowed');
  const grey = await approve.evaluate((button) => getComputedStyle(button).backgroundColor);
  await dialog.getByTestId('push-host-key-input').fill('SHA256:ExampleFingerprint');
  await expect(approve).toBeEnabled();
  expect(await approve.evaluate((button) => getComputedStyle(button).backgroundColor)).not.toBe(grey);
  await approve.click();
  await expect.poll(() => approved).toEqual({ target: 'srv-01.example.com', fingerprint: 'SHA256:ExampleFingerprint' });
  await expect(dialog).toHaveCount(0);
  await expect(page.getByTestId('discovery-ssh-test-result')).toContainText('Linux install: Connection succeeded'); // the Test went on
  expect(tests).toHaveLength(2);
  await expect(offer).toHaveCount(0);
});

test('discovered: an agent removed on the device says so on its row; a lost agent is reinstalled after a confirm', async ({ page }) => {
  const calls: string[] = [];
  const removed = { ...row, push: null, agent_removed: { at: '2026-12-17T08:00:00Z', node: '00000000-0000-0000-0000-0000000000e1',
    hostname: 'srv-01' } };
  const lost = { node: '00000000-0000-0000-0000-0000000000e2', nodeId: 'srv-02', hostname: 'srv-02',
    lastContact: '2026-12-12T08:00:00Z', lostSince: '2026-12-15T08:00:00Z',
    evidence: { at: '2026-12-17T07:00:00Z', source: 'neighbor', host: '00000000-0000-0000-0000-0000000000e3' } };
  await page.route((url) => url.pathname.includes('/api/v1/discovered') || url.pathname.includes('/push')
    || url.pathname.endsWith('/discovery/credentials') || url.pathname.endsWith('/discovery/lost-agents'), async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/discovery/credentials')) return json(route, { credentials: [sshAccount] });
    if (path.endsWith('/discovery/lost-agents')) return json(route, { total: 1, rows: [lost] });
    if (request.method() !== 'GET') calls.push(`${request.method()} ${path} ${request.postData() ?? ''}`);
    if (path.endsWith('/api/v1/discovered')) return json(route, { rows: [removed], total: 1 });
    return json(route, { ok: true }, 202);
  });
  await page.goto('/discovered');
  await expect(page.getByTestId(`discovered-row-${removed.key}`).getByTestId('discovered-agent-removed'))
    .toHaveText(/^Agent removed on the device /);
  const filter = page.getByTestId('discovered-lost-filter');
  await expect(filter).toHaveText('Agent lost (1)');
  await filter.getByRole('checkbox').click();
  const line = page.getByTestId(`discovered-lost-${lost.node}`);
  await expect(line).toContainText('Agent lost: the device is on the network, its agent stopped reporting');
  await expect(line).toContainText('(seen by Neighbor');
  await line.getByRole('button', { name: 'Reinstall' }).click();
  const ask = page.getByTestId('discovered-reinstall-confirm');
  await expect(ask.getByRole('heading')).toHaveText('Install the agent again on srv-02 with the account Linux install (octo-install)?');
  await ask.getByTestId('discovered-reinstall-confirm-cancel').click();
  await expect(ask).toHaveCount(0);
  expect(calls).toEqual([]);  // declined: nothing started
  await line.getByRole('button', { name: 'Reinstall' }).click();
  await page.getByTestId('discovered-reinstall-confirm-confirm').click();
  await expect.poll(() => calls[0]).toBe(`POST /api/v1/without-agent/${lost.evidence.host}/push `
    + '{"credentialId":"00000000-0000-0000-0000-0000000000a2","transport":"ssh","reinstall":true}');
});

test('discovery settings: lost-agent detection after 3 days for servers, 30 for workstations by default, each can be switched off', async ({ page }) => {
  let saved: Record<string, unknown> | null = null;
  await page.route((url) => url.pathname.endsWith('/discovery/agent-presence'), async (route) => {
    if (route.request().method() === 'PUT') {
      saved = route.request().postDataJSON();
      return json(route, presenceSettings({ ...saved, lost: 0 }));
    }
    return json(route, presenceSettings({ lost: 2 }));
  });
  await page.goto('/settings/discovery/push');
  const block = page.getByTestId('discovery-agent-presence');
  const servers = block.getByTestId('discovery-agent-presence-servers');
  const workstations = block.getByTestId('discovery-agent-presence-workstations');
  await expect(servers.getByLabel('Servers')).toHaveValue('3');
  await expect(workstations.getByLabel('Workstations')).toHaveValue('30');
  // away is not lost: the help says only a device still seen on the network while its agent is silent counts
  await expect(block).toContainText('A device that is away - on vacation, switched off, out of the office - is not lost');
  await expect(block.getByTestId('discovery-agent-presence-count')).toHaveText('Lost now: 2');
  await servers.getByRole('checkbox', { name: 'Off' }).click();
  await expect(servers.getByLabel('Servers')).toBeDisabled();
  await expect(workstations.getByLabel('Workstations')).toBeEnabled();
  await block.getByTestId('discovery-agent-presence-save').click();
  await expect.poll(() => saved).toEqual({ lostDays: null, lostDaysWorkstation: 30, notifyBell: true });
  await expect(block.getByTestId('discovery-agent-presence-count')).toHaveText('Lost now: 0');
  // the bell notification (L1) is on by default and can be switched off with the days
  await servers.getByRole('checkbox', { name: 'Off' }).click();
  await expect(block.getByTestId('discovery-agent-presence-bell')).toBeChecked();
  await block.getByTestId('discovery-agent-presence-bell').click();
  await block.getByTestId('discovery-agent-presence-save').click();
  await expect.poll(() => saved).toEqual({ lostDays: 3, lostDaysWorkstation: 30, notifyBell: false });
});

test('a lost agent shows in the bell with its whole message and links its node (L1, no alert rule needed)', async ({ page }) => {
  const node = '00000000-0000-0000-0000-0000000000c1';
  const message = 'Agent lost: srv-05.example.com is on the network, its agent stopped reporting (last contact 2026-12-14 08:05 UTC)';
  await page.route((url) => url.pathname.endsWith('/api/v1/notices'), (route) => json(route, bellOf([
    alertNotice('00000000-0000-0000-0000-0000000000c2', new Date(Date.now() - 5 * 60000).toISOString(), 'agent_lost', { message, nodeId: node, node: 'app-05.example.com' }),
  ])));
  await page.goto('/settings/discovery');
  await page.getByTestId('notifications-bell').click();
  const item = page.getByTestId('notification-agent_lost');
  await expect(item).toContainText(message);  // not "agent_lost", and not cut
  await expect(item).toContainText('5 min');
  await expect(item.getByRole('link')).toHaveAttribute('href', `/nodes/${node}`);
});

test('the bell names every event, links their nodes and signals a new alert when the list is full', async ({ page }) => {
  const node = '00000000-0000-0000-0000-0000000000d1';
  const row = (n: number, event: string, data: object) =>
    alertNotice(`00000000-0000-0000-0000-0000000001${String(n).padStart(2, '0')}`, new Date(Date.now() - n * 60000).toISOString(), event, data);
  const old = [
    row(10, 'remediation_fix_source_behind', { message: 'Fix source behind: Example App on app-05', nodeId: node }),
    row(11, 'some_event_of_later', {}),
    ...Array.from({ length: 8 }, (_, i) => row(12 + i, 'job_failed', { message: `Job ${i} failed on srv-05` })),
  ];
  let alerts = old;
  await page.clock.install();
  await page.route((url) => url.pathname.endsWith('/api/v1/notices'), (route) => json(route, bellOf(alerts)));
  await page.goto('/settings/discovery');
  const bell = page.getByTestId('notifications-bell');
  await expect(bell).toContainText('9+');
  await expect(bell.locator('svg.animate-pulse')).toHaveCount(0);  // the first read is no news

  // still ten rows: the newest came, the oldest left
  alerts = [row(1, 'node_offline', { message: "Node 'app-06' went offline", node: 'app-06', nodeId: node }), ...old.slice(0, 9)];
  await page.clock.runFor(61_000);
  await expect(bell.locator('svg.animate-pulse')).toHaveCount(1);

  await bell.click();
  const behind = page.getByTestId('notification-remediation_fix_source_behind');
  await expect(behind).toContainText('Auto-Fix: fix source behind');
  await expect(behind.getByRole('link')).toHaveAttribute('href', `/nodes/${node}`);
  await expect(page.getByTestId('notification-node_offline').getByRole('link')).toHaveAttribute('href', `/nodes/${node}`);
  await expect(page.getByTestId('notification-some_event_of_later')).toContainText('some event of later');
  await expect(bell.locator('svg.animate-pulse')).toHaveCount(0);
});

test('trust on first use is off by default, says its risk and asks before it goes on', async ({ page }) => {
  const keyAccount = { ...sshAccount, auth: 'key', keyFrom: ['192.0.2.4'], trustFirstUse: false };
  let patched: { trustFirstUse?: boolean } | null = null;
  await page.route((url) => url.pathname.endsWith('/discovery/credentials'), (route) =>
    json(route, { credentials: [{ ...keyAccount, trustFirstUse: !!patched?.trustFirstUse }] }));
  await page.route((url) => url.pathname.endsWith(`/discovery/credentials/${keyAccount.id}`), (route) => {
    patched = route.request().postDataJSON();
    return json(route, { ...keyAccount, trustFirstUse: true });
  });
  await page.goto('/settings/discovery/push');
  const setting = page.getByTestId(`discovery-first-use-${keyAccount.id}`);
  await expect(setting.getByRole('checkbox')).not.toBeChecked();
  await expect(setting).toContainText('whoever impersonates a host at the first connection gets a root push');
  await setting.getByRole('checkbox').click();
  const ask = page.getByTestId('discovery-first-use-confirm');
  await expect(ask).toContainText('Whoever impersonates a host at that moment gets the agent installed as root');
  await ask.getByTestId('discovery-first-use-confirm-confirm').click();
  // it shows the saved state, after the account list was read again
  await expect.poll(() => patched).toEqual({ trustFirstUse: true });
  await expect(setting.getByRole('checkbox')).toBeChecked();
});

test('waiting installations: the Discovered row follows its job to the approval, the bell and Tasks lead to the dialog', async ({ page }) => {
  let stage = 0;
  const queued = { ...job, status: 'queued', step: 'queued', host_fingerprint: null };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) =>
    json(route, { rows: [{ ...row, push: stage === 0 ? queued : job }], total: 1 }));
  await page.route((url) => url.pathname.endsWith('/client-push/waiting'), (route) =>
    json(route, { count: 2, jobs: [{ id: job.id, target: 'srv-01.example.com', fingerprint: job.host_fingerprint, since: job.updated_at },
      { id: '00000000-0000-0000-0000-0000000000f9', target: 'srv-02.example.com', fingerprint: 'SHA256:Other', since: job.updated_at }] }));
  await page.route((url) => url.pathname.endsWith('/api/v1/notices'), (route) => json(route, { ...bellOf([]), unread: 2, notices: [
    { id: 'host-keys', kind: 'host_key', state: 'waiting', version: job.id, at: job.updated_at, read: false, shown: true, data: { count: 2, jobId: job.id } }] }));
  await page.route((url) => url.pathname.endsWith('/client-push/jobs'), (route) => json(route, { jobs: [job] }));
  await page.goto('/discovered');
  const state = page.getByTestId(`push-state-${job.id}`);
  await expect(state.getByTestId('push-state-text')).toHaveText('Queued');
  stage = 1; // the worker read the key: the row says so without a reload of the page
  await expect(state.getByTestId('push-state-text')).toHaveText('Host key needs approval', { timeout: 15000 });
  await expect(state).toContainText('SHA256:ExampleFingerprint');
  // the row's one action is Approve, in the same place as every row's primary button; it opens the dialog
  const primary = page.getByTestId('discovered-primary');
  await expect(primary.getByTestId('push-approve-host-key')).toHaveText('Approve host key');
  await expect(state.getByTestId('push-approve-host-key')).toHaveCount(0);
  await primary.getByTestId('push-approve-host-key').click();
  await expect(page.getByTestId('push-host-key-dialog')).toBeVisible();
  await page.keyboard.press('Escape');

  // the bell: one entry, to the oldest job's approval dialog
  await page.getByRole('button').filter({ has: page.locator('svg.lucide-bell') }).first().click();
  const entry = page.getByTestId('notifications-host-key-waiting');
  await expect(entry).toContainText('2 installations wait for a host key approval');
  await expect(entry.getByTestId('notice-remove')).toHaveCount(0);  // it waits: not to be removed
  await entry.getByRole('link').click();
  await expect(page).toHaveURL(new RegExp(`/settings/discovery/push\\?approve=${job.id}$`));
  await expect(page.getByTestId('push-host-key-dialog')).toBeVisible();

  // Tasks: the same entry
  await page.goto('/tasks');
  const task = page.getByRole('link', { name: 'Host key approval' });
  await expect(task).toHaveAttribute('href', `/settings/discovery/push?approve=${job.id}`);
  await expect(page.getByText('srv-01.example.com, srv-02.example.com')).toBeVisible();
});

test('a push job opens its timeline from the job list and from the Discovered row; lists never read it', async ({ page }) => {
  const failed = { ...job, status: 'retry', step: 'retry', attempt: 1, error: 'SSH installation failed with exit code 1: sudo: a password is required' };
  // R6-1: a long host key and a long error are shown in full (wrapped), never cut with "..."
  const fingerprint = `SHA256:${'Zy9Xw8Vu7Ts6'.repeat(4)}Qr5Po4Nm3Lk2`;
  const longError = `SSH installation failed with exit code 1: ${'the installer could not write /opt/octofleet-agent/state, '.repeat(4)}sudo: a password is required`;
  const detail = { ...failed, error: longError, host_fingerprint: fingerprint, target: 'srv-01.example.com', next_attempt_at: '2026-12-15T09:06:00Z', deadline_at: '2026-12-22T08:05:00Z',
    account: { id: sshAccount.id, name: sshAccount.name },
    install_output: 'Installing agent to /opt/octofleet-agent...\nsudo: a password is required', install_exit_code: 1,
    steps: [
      { attempt: 1, step: 'queued', startedAt: '2026-12-15T08:05:00Z', durationMs: null, result: 'ok', detail: 'SSH to srv-01.example.com with the account Linux install' },
      { attempt: 1, step: 'host_key_decision', startedAt: '2026-12-15T08:05:02Z', durationMs: 12, result: 'ok', detail: 'via pinned' },
      { attempt: 1, step: 'installed', startedAt: '2026-12-15T08:05:03Z', durationMs: 4200, result: 'failed', detail: failed.error },
      { attempt: 1, step: 'retried', startedAt: '2026-12-15T08:05:08Z', durationMs: null, result: 'retry', detail: 'next attempt in an hour' },
      // one long word (a fingerprint, a path): wraps in its cell, the dialog never scrolls sideways
      { attempt: 1, step: 'host_key_read', startedAt: '2026-12-15T08:05:09Z', durationMs: 30, result: 'ok',
        detail: `192.0.2.21 presented SHA256:${'Ab1Cd2Ef3Gh4'.repeat(12)}/home/octofleet-push/octofleet-stage/install.sh` },
    ] };
  const reads: string[] = [];
  await page.route((url) => url.pathname.includes('/client-push/jobs'), (route) => {
    const path = new URL(route.request().url()).pathname;
    reads.push(path);
    return path.endsWith(`/client-push/jobs/${job.id}`) ? json(route, detail) : json(route, { jobs: [failed] });
  });
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) =>
    json(route, { rows: [{ ...row, push: failed }], total: 1 }));
  await page.goto('/settings/discovery/push');
  await expect(page.getByTestId(`push-state-${job.id}`)).toBeVisible();
  expect(reads.filter((path) => path.endsWith(job.id))).toEqual([]);
  await page.getByTestId(`push-state-${job.id}`).getByTestId('push-details').click();
  const dialog = page.getByTestId('push-job-detail');
  await expect(dialog.getByRole('heading', { name: 'Installation on srv-01.example.com' })).toBeVisible();
  await expect(dialog).toContainText('Linux install');
  await expect(dialog.getByTestId('push-step-host_key_decision')).toContainText('Host key decision');
  await expect(dialog.getByTestId('push-step-host_key_decision')).toContainText('via pinned');
  await expect(dialog.getByTestId('push-step-installed')).toContainText('4.2 s');
  await expect(dialog.getByTestId('push-step-host_key_read')).toContainText('presented SHA256:');
  const sideways = await dialog.evaluate((el) => [el, ...el.querySelectorAll('[data-slot="table-container"]')]
    .filter((box) => box.scrollWidth > box.clientWidth + 1).length);
  expect(sideways).toBe(0);
  // the fingerprint and the error: every character visible (no "...", no clipping), the dialog still not sideways
  await expect(dialog.getByTestId('push-job-fingerprint')).toHaveText(fingerprint);
  await expect(dialog.getByTestId('push-job-error')).toHaveText(longError);
  for (const id of ['push-job-fingerprint', 'push-job-error']) {
    const cut = await dialog.getByTestId(id).evaluate((el) => {
      const cell = el.closest('dd')!;
      return { clipped: cell.scrollWidth > cell.clientWidth + 1, ellipsis: getComputedStyle(cell).textOverflow === 'ellipsis',
        nowrap: getComputedStyle(cell).whiteSpace === 'nowrap' };
    });
    expect(cut).toEqual({ clipped: false, ellipsis: false, nowrap: false });
  }
  // R6-11: Copy next to both, the same control as on Trusted host keys; the clipboard gets the whole text
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
  for (const [id, text] of [['push-job-fingerprint', fingerprint], ['push-job-error', longError]]) {
    await dialog.getByTestId(`${id}-copy`).click();
    await expect(dialog.getByTestId(`${id}-copy`)).toHaveText('Copied');
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(text);
  }
  await expect(dialog.getByTestId('push-job-fingerprint-copy')).toHaveAttribute('aria-label', 'Copy the host key fingerprint');
  await expect(dialog.getByTestId('push-step-installed')).toContainText('sudo: a password is required');
  await expect(dialog.getByTestId('push-job-output')).toContainText('exit code 1');
  await expect(dialog.getByTestId('push-job-output').locator('pre')).toHaveText('Installing agent to /opt/octofleet-agent...\nsudo: a password is required');
  const diagnostics = { about: 'Octofleet client push diagnostics', job: { id: job.id }, timeline: detail.steps };
  await page.route((url) => url.pathname.endsWith(`/client-push/jobs/${job.id}/diagnostics`), (route) => json(route, diagnostics));
  const download = page.waitForEvent('download');
  await dialog.getByTestId('push-job-diagnostics').click();
  const file = await download;
  expect(file.suggestedFilename()).toBe(`client-push-${job.id}.json`);
  const saved = readFileSync(await file.path(), 'utf8');
  expect(JSON.parse(saved)).toEqual(diagnostics);
  await dialog.getByRole('button', { name: 'Close' }).first().click();
  await expect(dialog).toHaveCount(0);
  await page.goto('/discovered');
  await page.getByTestId(`discovered-row-${row.key}`).getByTestId('push-details').click();
  await expect(page.getByTestId('push-job-detail').getByTestId('push-step-retried')).toContainText('Retry');
});

test('Cancel install: an open install is cancelled from the row menu after the app confirm naming the host; then Install agent', async ({ page }) => {
  const waiting = { ...row, push: { ...job } };
  let current: object = waiting;
  const calls: string[] = [];
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [current], total: 1 }));
  await page.route((url) => url.pathname.endsWith('/discovery/credentials'), (route) => json(route, { credentials: [sshAccount] }));
  await page.route((url) => url.pathname.endsWith(`/client-push/jobs/${job.id}/cancel`), (route) => {
    calls.push(route.request().method());
    current = { ...waiting, push: { ...job, status: 'cancelled', step: 'cancelled', error: 'Cancelled by admin' } };
    return json(route, { id: job.id, status: 'cancelled' });
  });
  await page.goto('/discovered');
  const shown = page.getByTestId(`discovered-row-${row.key}`);
  const actions = shown.getByTestId('discovered-actions');
  await expect(actions.getByTestId('push-cancel')).toHaveCount(0);  // the state only; the action is in "..."
  await actions.getByRole('button', { name: /More actions/ }).click();
  await page.getByTestId('discovered-menu-cancel').click();
  const confirm = page.getByTestId('push-cancel-confirm');
  await expect(confirm).toContainText('Cancel the install on srv-01.example.com?');
  await confirm.getByTestId('push-cancel-confirm-cancel').click();
  expect(calls).toEqual([]);  // declined: nothing sent
  await actions.getByRole('button', { name: /More actions/ }).click();
  await page.getByTestId('discovered-menu-cancel').click();
  await confirm.getByTestId('push-cancel-confirm-confirm').click();
  await expect.poll(() => calls).toEqual(['POST']);
  await expect(shown.getByTestId(`push-state-${job.id}`).getByTestId('push-state-text')).toHaveText('Cancelled');
  // a deliberate cancel is not shown as an error: its reason is not red
  await expect(shown.getByTestId('push-state-error')).toHaveText('Cancelled by admin');
  await expect(shown.getByTestId('push-state-error').locator('span')).not.toHaveClass(/text-red/);
  await expect(actions.getByRole('button', { name: 'Retry now' })).toHaveCount(0);
  await expect(actions.getByRole('button', { name: 'Install agent', exact: true })).toBeVisible();
});

test('deleting an installation account names its open installs; a failed job whose account is gone offers no Retry', async ({ page }) => {
  const orphan = { ...job, id: '00000000-0000-0000-0000-0000000000f5', status: 'failed', step: 'credential_missing',
    error: 'Installation credential is missing', account_gone: true };
  let deleted = false;
  await page.route((url) => url.pathname.endsWith('/discovery/credentials'), (route) => json(route, { credentials: [sshAccount] }));
  await page.route((url) => url.pathname.endsWith('/client-push/jobs'), (route) => json(route, { jobs: [orphan] }));
  await page.route((url) => url.pathname.endsWith(`/discovery/credentials/${sshAccount.id}/open-jobs`), (route) => json(route, { openJobs: 2 }));
  await page.route((url) => url.pathname.endsWith(`/discovery/credentials/${sshAccount.id}`), (route) => {
    deleted = route.request().method() === 'DELETE';
    return json(route, { status: 'deleted', cancelledJobs: 2 });
  });
  await page.goto('/settings/discovery/push');
  const state = page.getByTestId(`push-state-${orphan.id}`);
  await expect(state.getByTestId('push-account-gone')).toHaveText(/installation account was deleted: install again with another account/);
  await expect(state.getByRole('button', { name: 'Retry now' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Delete Linux install' }).click();
  const confirm = page.getByTestId('discovery-account-delete-confirm');
  await expect(confirm).toContainText('Delete the account Linux install?');
  await expect(confirm).toContainText('It cancels its 2 open installs');
  await confirm.getByTestId('discovery-account-delete-confirm-confirm').click();
  await expect.poll(() => deleted).toBe(true);
});

test('install dialog: outside the scope it says so and Install stays off; an unknown host key waits for an approval', async ({ page }) => {
  const free = { ...row, push: null };
  let answer: object = { hostId: free.id, address: null, ok: false, hostKey: null,
    problems: [{ code: 'outside_scope', text: 'srv-01.example.com is outside the scope', scope: 'example.org' }] };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [free], total: 1 }));
  await page.route((url) => url.pathname.endsWith('/discovery/credentials'), (route) => json(route, { credentials: [sshAccount] }));
  await page.route((url) => url.pathname.endsWith('/client-push/precheck'), (route) => json(route, { hosts: [answer] }));
  await page.goto('/discovered');
  await page.getByTestId(`discovered-row-${free.key}`).getByRole('button', { name: 'Install agent' }).click();
  const dialog = page.getByTestId('install-dialog');
  await expect(dialog.getByTestId('install-dialog-check')).toHaveText("Outside the account's scope (example.org).");
  await expect(dialog.getByTestId('install-dialog-install')).toBeDisabled();
  await dialog.getByRole('button', { name: 'Cancel' }).first().click();
  answer = { hostId: free.id, address: '10.0.0.21', ok: true, problems: [], hostKey: 'approval' };
  await page.getByTestId(`discovered-row-${free.key}`).getByRole('button', { name: 'Install agent' }).click();
  await expect(dialog.getByTestId('install-dialog-check')).toContainText('the install waits until you approve it');
  await expect(dialog.getByTestId('install-dialog-install')).toBeEnabled();
});

test('a failed install whose account was deleted offers Install agent on its row, not Retry now', async ({ page }) => {
  const orphan = { ...row, push: { ...job, status: 'failed', step: 'credential_missing', error: 'Installation credential is missing',
    account_gone: true } };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [orphan], total: 1 }));
  await page.route((url) => url.pathname.endsWith('/discovery/credentials'), (route) => json(route, { credentials: [sshAccount] }));
  await page.goto('/discovered');
  const shown = page.getByTestId(`discovered-row-${row.key}`);
  await expect(shown.getByTestId('push-account-gone')).toBeVisible();
  const actions = shown.getByTestId('discovered-actions');
  await expect(actions.getByRole('button', { name: 'Retry now' })).toHaveCount(0);
  await expect(actions.getByRole('button', { name: 'Install agent', exact: true })).toBeVisible();
});

test('bulk Install agent: the dialog names the host count and what the pre-check found, and queues the ones that pass', async ({ page }) => {
  const second = { ...row, key: 'host:00000000-0000-0000-0000-0000000000f6', id: '00000000-0000-0000-0000-0000000000f6',
    hostname: 'srv-02', fqdn: 'srv-02.example.org', ip: '10.0.0.22', mac: '02a7000000f6', push: null };
  const first = { ...row, push: null };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [first, second], total: 2 }));
  await page.route((url) => url.pathname.endsWith('/discovery/credentials'), (route) => json(route, { credentials: [sshAccount] }));
  await page.route((url) => url.pathname.endsWith('/client-push/precheck'), (route) => json(route, { hosts: [
    { hostId: first.id, address: '10.0.0.21', ok: true, problems: [], hostKey: 'approval' },
    { hostId: second.id, address: null, ok: false, hostKey: null,
      problems: [{ code: 'outside_scope', text: 'srv-02.example.org is outside the scope', scope: '*.example.com' }] }] }));
  let bulk: unknown = null;
  await page.route((url) => url.pathname.endsWith('/client-push/bulk'), (route) => {
    bulk = route.request().postDataJSON();
    return json(route, { queued: [{ hostId: first.id, jobId: job.id }], skipped: [] }, 202);
  });
  await page.goto('/discovered');
  await page.getByTestId('discovered-choose-all').check();
  await page.getByTestId('discovered-bulk-install').click();
  const dialog = page.getByTestId('install-dialog');
  await expect(dialog.getByRole('heading')).toHaveText('Install agent on 2 devices');
  await expect(dialog.getByTestId('install-dialog-summary')).toHaveText(
    "1 of 2 can be installed. 1 outside the account's scope. 1 waits for a host key approval.");
  await expect(dialog.getByTestId('install-dialog-hosts')).toContainText("srv-02.example.org - 10.0.0.22 - Outside the account's scope (*.example.com).");
  await dialog.getByTestId('install-dialog-install').click();
  await expect.poll(() => bulk).toEqual({ hostIds: [first.id], credentialId: sshAccount.id });
  await expect(dialog).toHaveCount(0);
});

/** Click an app dialog's button by mouse (no force), after checking that it is what the mouse would hit: no overlay -
 * of its own dialog or of one opened before - lies on top of it */
async function clickOnTop(page: Page, button: Locator) {
  await expect(button).toBeVisible();
  await button.click({ trial: true }); // visible, stable (the dialog's zoom-in is over), receives the pointer
  const box = await button.boundingBox();
  if (!box) throw new Error('no box');
  const hit = await page.evaluate(({ x, y }) => document.elementFromPoint(x, y)?.closest('button')?.getAttribute('data-testid'),
    { x: box.x + box.width / 2, y: box.y + box.height / 2 });
  expect(hit).toBe(await button.getAttribute('data-testid'));
  // and it stays so: the dialog lies inside its own overlay (one portal) - an overlay beside it in <body> could be
  // mounted after it and cover it (the click then only closed the dialog), whatever the timing
  expect(await button.evaluate((b) => b.closest('[role="dialog"]')?.parentElement?.matches('.fixed.inset-0[data-state="open"]'))).toBe(true);
  await button.click();
}

test('every app confirm takes a mouse click on its button, also after other dialogs were opened and closed', async ({ page }) => {
  // Settings -> Discovery -> Client push: the account form opened and closed twice, a job's Details opened and closed - then Delete
  const open = { ...job, status: 'retry', step: 'retry' };
  const deletes: string[] = [];
  await page.route((url) => url.pathname.endsWith('/discovery/credentials'), (route) => json(route, { credentials: [sshAccount] }));
  await page.route((url) => url.pathname.endsWith('/client-push/jobs'), (route) => json(route, { jobs: [open] }));
  await page.route((url) => url.pathname.endsWith(`/client-push/jobs/${open.id}`), (route) => json(route, { ...open, target: 'srv-01.example.com',
    account: { id: sshAccount.id, name: sshAccount.name }, install_output: null, install_exit_code: null, steps: [] }));
  await page.route((url) => url.pathname.endsWith(`/discovery/credentials/${sshAccount.id}/open-jobs`), (route) => json(route, { openJobs: 0 }));
  await page.route((url) => url.pathname.endsWith(`/discovery/credentials/${sshAccount.id}`), (route) => {
    deletes.push(route.request().method());
    return json(route, { status: 'deleted', cancelledJobs: 0 });
  });
  await page.goto('/settings/discovery/push');
  for (let round = 0; round < 2; round += 1) {
    await page.getByTestId('discovery-ssh-account-add').click();
    await expect(page.getByTestId('discovery-ssh-account-form')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByTestId('discovery-ssh-account-form')).toHaveCount(0);
  }
  await page.getByTestId(`push-state-${open.id}`).getByTestId('push-details').click();
  await expect(page.getByTestId('push-job-detail')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByTestId('push-job-detail')).toHaveCount(0);
  await page.getByRole('button', { name: 'Delete Linux install' }).click();
  await clickOnTop(page, page.getByTestId('discovery-account-delete-confirm-confirm'));
  await expect.poll(() => deletes).toEqual(['DELETE']);

  // Discovered: Cancel install declined once, the job's Details opened and closed - then Cancel install
  const cancels: string[] = [];
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [{ ...row, push: open }], total: 1 }));
  await page.route((url) => url.pathname.endsWith(`/client-push/jobs/${open.id}/cancel`), (route) => {
    cancels.push(route.request().method());
    return json(route, { id: open.id, status: 'cancelled' });
  });
  await page.goto('/discovered');
  const shown = page.getByTestId(`discovered-row-${row.key}`);
  const cancelFromMenu = async () => {  // on this list Cancel install is in the row's "..." menu
    await shown.getByTestId('discovered-actions').getByRole('button', { name: /More actions/ }).click();
    await page.getByTestId('discovered-menu-cancel').click();
  };
  await cancelFromMenu();
  await clickOnTop(page, page.getByTestId('push-cancel-confirm-cancel'));
  await shown.getByTestId('push-details').click();
  await expect(page.getByTestId('push-job-detail')).toBeVisible();
  await page.keyboard.press('Escape');
  await cancelFromMenu();
  await clickOnTop(page, page.getByTestId('push-cancel-confirm-confirm'));
  await expect.poll(() => cancels).toEqual(['POST']);

  // Trusted host keys: Revoke's confirm opened and declined - then Forget
  const entry = hostKeyRow({ aliases: ['srv-01', '192.0.2.96'] });
  const forgets: unknown[] = [];
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys'), (route) =>
    json(route, { total: 1, keyTypes: ['ssh-ed25519'], rows: [entry] }));
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys/forget'), (route) => {
    forgets.push(route.request().postDataJSON());
    return json(route, { forgotten: 1 });
  });
  await page.goto('/settings/discovery/host-keys');
  const keyRow = page.getByTestId(`discovery-host-key-${entry.key}`);
  await keyRow.getByRole('button', { name: 'Revoke' }).click();
  await clickOnTop(page, page.getByTestId('discovery-host-keys-confirm-cancel'));
  await keyRow.getByRole('button', { name: 'Forget' }).click();
  await clickOnTop(page, page.getByTestId('discovery-host-keys-confirm-confirm'));
  await expect.poll(() => forgets).toEqual([{ keys: [entry.key] }]);
});

test('the sudoers file is per user: an account says which other accounts with its user share it', async ({ page }) => {
  const line = (id: string) => `ssh-ed25519 AAAAC3Example octofleet-push-${id}`;
  const first = { ...sshAccount, id: '00000000-0000-0000-0000-0000000000b1', name: 'Site A', username: 'octofleet-push',
    auth: 'key', keyFrom: ['192.0.2.10'], keyLine: line('00000000-0000-0000-0000-0000000000b1'), setupCommand: 'useradd octofleet-push' };
  const second = { ...first, id: '00000000-0000-0000-0000-0000000000b2', name: 'Site B', keyLine: line('00000000-0000-0000-0000-0000000000b2') };
  const other = { ...first, id: '00000000-0000-0000-0000-0000000000b3', name: 'Lab', username: 'svc-lab', keyLine: line('00000000-0000-0000-0000-0000000000b3') };
  await page.route((url) => url.pathname.endsWith('/discovery/credentials'), (route) =>
    json(route, { credentials: [first, second, other], outboundAddresses: [] }));
  await page.goto('/settings/discovery/push');
  const sudoers = page.getByTestId(`discovery-key-sudoers-${first.id}`);
  await expect(sudoers).toContainText('The sudoers line goes to /etc/sudoers.d/octofleet-push - one file per user name, not per account');
  await expect(sudoers).toContainText('Also uses it: Site B.');
  await page.getByTestId('discovery-key-account').selectOption(other.id);
  await expect(page.getByTestId(`discovery-key-line-${other.id}`)).toHaveText(other.keyLine);
  await expect(page.getByTestId(`discovery-key-sudoers-${other.id}`)).toContainText('/etc/sudoers.d/svc-lab');
  await expect(page.getByTestId(`discovery-key-sudoers-${other.id}`)).not.toContainText('Also uses it');
});

test('overview: every amber count is a link to what it counts, in a real plural; the AD page marks the linked source', async ({ page }) => {
  const handshake = 'dc-01.example.com:636 closed the TLS handshake - the server has no certificate for LDAPS (a domain controller needs one)';
  const stoppedJob = { ...job, status: 'failed', step: 'host_key_mismatch', error: 'The SSH host key of srv-01.example.com was refused' };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/status'), (route) => json(route, { methods: [
    { method: `ad:${source.id}`, sourceId: source.id, name: source.name, lastRunAt: '2026-12-16T10:00:00Z', lastOkAt: '2026-12-16T10:00:00Z',
      ok: true, counts: { computers: 58, full: true, dc: 'dc-02.example.com' }, lastError: null, lastErrorAt: null, failures: 0 },
    { method: `addc:${source.id}:dc-01.example.com`, sourceId: source.id, name: source.name, dc: 'dc-01.example.com',
      lastRunAt: '2026-12-16T10:00:00Z', lastOkAt: null, ok: false, counts: {}, lastError: handshake, lastErrorAt: '2026-12-16T10:00:00Z', failures: 1 },
    { method: 'neighbor', lastRunAt: '2026-12-16T08:12:00Z', lastOkAt: null, ok: false, lastError: 'agent report rejected',
      lastErrorAt: '2026-12-16T08:12:00Z', counts: {} }] }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/sources'), (route) => json(route, { sources: [
    { ...source, last_skipped: [{ dc: 'dc-01.example.com', reason: handshake }] }] }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/credentials'), (route) => json(route, { credentials: [sshAccount] }));
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys/summary'), (route) =>
    json(route, { counts: { hand: 1, imported: 0, ca: 0, revoked: 0 }, trusted: 1, revoked: 0, total: 1, mismatchJobs: 1, revokedJobs: 0,
      mismatchDays: 7, stoppedJobs: [{ id: stoppedJob.id, reason: 'mismatch', target: 'srv-01.example.com' }] }));
  await page.goto('/settings/discovery');
  const ad = page.getByTestId('discovery-card-ad-problem');
  await expect(ad).toHaveText('1 domain controller skipped - no LDAPS certificate');
  await expect(ad.getByRole('link')).toHaveAttribute('href', `/settings/discovery/ad?source=${source.id}`);
  const keys = page.getByTestId('discovery-card-host-keys-problem');
  await expect(keys).toHaveText('1 job stopped by a key mismatch on srv-01.example.com in the last 7 days');
  await expect(keys.getByRole('link')).toHaveAttribute('href', `/settings/discovery/push?job=${stoppedJob.id}`);
  // a failed method links to its page; a count of one says it in the singular
  await expect(page.getByTestId('discovery-card-neighbors-problem').getByRole('link')).toHaveAttribute('href', '/settings/discovery/neighbors');
  await expect(page.getByTestId('discovery-card-push')).toContainText('1 SSH installation account');
  await expect(page.getByTestId('discovery-card-ad')).toContainText('1 of 1 source scans on schedule');
  // the AD page: the linked source is marked, its skipped DC says how the DC gets a certificate
  await ad.getByRole('link').click();
  await expect(page).toHaveURL(new RegExp(`/settings/discovery/ad\\?source=${source.id}$`));
  await expect(page.getByTestId(`discovery-source-${source.id}`)).toHaveAttribute('data-marked', 'true');
  await expect(page.getByTestId(`discovery-source-skipped-${source.id}`).getByTestId('discovery-ldaps-docs')).toHaveAttribute('href',
    /discovery\/ldaps\.md$/);
});

test('discovery schedule: when each method runs next, the neighbor report interval and a recurring probe per subnet', async ({ page }) => {
  const puts: { path: string; body: Record<string, unknown> }[] = [];
  type Schedule = { id: string; cidr: string; every: string; weekday: number | null; nextRunAt: string;
    lastQueuedAt: string | null; lastSkippedAt: string | null; lastJob: { id: string; status: string; found: number } | null };
  let schedules: Schedule[] = [{ id: '00000000-0000-0000-0000-0000000000c1', cidr: '10.20.0.0/24', every: 'daily', weekday: null,
    nextRunAt: '2026-12-18T21:00:00Z', lastQueuedAt: '2026-12-17T21:00:00Z', lastSkippedAt: null,
    lastJob: { id: '00000000-0000-0000-0000-0000000000c2', status: 'completed', found: 4 } }];
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/sources'), (route) => json(route, { sources: [
    { ...source, schedule_minutes: 60, last_run_at: '2020-01-01T00:00:00Z' }] }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/neighbor-groups'), (route) => json(route, { groupIds: ['g1'] }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/probes'), (route) => json(route, { enabled: true, rate: 10,
    concurrency: 20, maxRunMinutes: 240, exclude: [], inWindow: false, maxAddresses: 65536, jobs: [],
    window: { start: '22:00', end: '05:00', days: [1, 2, 3, 4, 5], timezone: 'Europe/Berlin' } }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/neighbor-settings'), (route) => {
    if (route.request().method() === 'PUT') {
      const body = route.request().postDataJSON();
      puts.push({ path: 'neighbor-settings', body });
      return json(route, { skipInterfaces: [], reportMinutes: body.reportMinutes });
    }
    return json(route, { skipInterfaces: [], defaults: [], reportMinutes: 60 });
  });
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/probe-schedules'), (route) => {
    if (route.request().method() === 'PUT') {
      const body = route.request().postDataJSON();
      puts.push({ path: 'probe-schedules', body });
      schedules = [...schedules, { ...schedules[0], id: '00000000-0000-0000-0000-0000000000c3', cidr: body.cidr, every: body.every,
        weekday: body.weekday, lastQueuedAt: null, lastJob: null, nextRunAt: '2026-12-23T21:00:00Z' }];
    }
    return json(route, { schedules });
  });
  await page.goto('/settings/discovery');
  const schedule = page.getByTestId('discovery-schedule-card');
  await expect(schedule).toContainText('like the discovery schedules per method of ConfigMgr and the scan schedules per target of Lansweeper');
  const ad = schedule.getByTestId(`discovery-schedule-ad-${source.id}`);
  await expect(ad).toContainText('every hour');  // R6-3: not "every 1 hour"
  await expect(ad).not.toContainText('every 1 hour');
  await expect(ad.getByTestId('discovery-schedule-next')).toHaveText('due now - at the next check');
  await expect(ad.getByRole('link')).toHaveAttribute('href', `/settings/discovery/ad?source=${source.id}`);
  const neighbors = schedule.getByTestId('discovery-schedule-neighbors');
  await expect(neighbors).toContainText('each agent within an hour, on its own clock');
  await neighbors.getByLabel('How often agents report their neighbor table').selectOption('15');
  await expect(schedule.getByRole('status')).toHaveText('Agents report every 15 minutes from their next policy check');
  expect(puts[0]).toEqual({ path: 'neighbor-settings', body: { reportMinutes: 15 } });
  const daily = schedule.getByTestId('discovery-schedule-probe-10.20.0.0/24');
  await expect(daily).toContainText('Last run: Completed');
  await expect(schedule.getByTestId('discovery-schedule-window')).toHaveText(
    'A recurring probe is queued when the probe window opens: 22:00 Europe/Berlin, Mon, Tue, Wed, Thu, Fri.');
  // a weekly probe: the days without a window cannot be chosen
  const add = schedule.getByTestId('discovery-schedule-add');
  await add.getByLabel('Subnet (CIDR)').fill('10.30.0.0/24');
  await add.getByTestId('discovery-schedule-add-every').selectOption('weekly');
  await expect(add.getByTestId('discovery-schedule-add-day').locator('option[value="7"]')).toBeDisabled();
  await add.getByTestId('discovery-schedule-add-day').selectOption('3');
  await add.getByRole('button', { name: 'Add recurring probe' }).click();
  await expect(schedule.getByTestId('discovery-schedule-probe-10.30.0.0/24')).toBeVisible();
  expect(puts[1]).toEqual({ path: 'probe-schedules', body: { cidr: '10.30.0.0/24', every: 'weekly', weekday: 3 } });
});

test('R6-9: the install form says Loading accounts until they arrive, then offers them', async ({ page }) => {
  const second = { ...sshAccount, id: '00000000-0000-0000-0000-0000000000a3', name: 'Linux install 2' };
  const release = await holdBack(page, { '/discovery/credentials': { credentials: [sshAccount, second] } });
  await page.goto('/settings/discovery/push');
  const select = page.locator('#settings-push-jobs-account');
  await expect(select).toBeVisible();
  await expect(select).toBeDisabled();
  await expect(select.locator('option')).toHaveText(['Loading accounts']);
  release();
  await expect(select).toBeEnabled();
  await expect(select.locator('option')).toHaveText(['Select account', 'Linux install', 'Linux install 2']);
  await select.selectOption({ label: 'Linux install 2' });
  await expect(select).toHaveValue(second.id);
});

test('R6-7: Discovered keeps every key typed at full speed in the search, OS and OU fields; the URL follows', async ({ page }) => {
  const searched: string[] = [];
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), async (route) => {
    searched.push(new URL(route.request().url()).searchParams.get('search') ?? '');
    await new Promise((resolve) => setTimeout(resolve, 120));  // the list answers while the user still types
    return json(route, { rows: [row], total: 1 });
  });
  await page.goto('/discovered');
  const field = page.getByTestId('discovered-search');
  await field.click();
  await field.pressSequentially('linux-app42');  // no delay: the round 6 test left '3'
  await expect(field).toHaveValue('linux-app42');
  await expect(page).toHaveURL(/[?&]search=linux-app42(&|$)/);
  await expect.poll(() => searched.at(-1)).toBe('linux-app42');
  await field.pressSequentially('-01');
  await expect(field).toHaveValue('linux-app42-01');
  await expect(page).toHaveURL(/[?&]search=linux-app42-01(&|$)/);
  const os = page.getByTestId('discovered-os-name');
  await os.click();
  await os.pressSequentially('debian13');
  await expect(os).toHaveValue('debian13');
  await expect(page).toHaveURL(/[?&]os_name=debian13(&|$)/);
  await expect(field).toHaveValue('linux-app42-01');  // the other field kept its text
  const ou = page.getByTestId('discovered-ou-filter');
  await ou.click();
  await ou.pressSequentially('Servers/Linux');
  await expect(ou).toHaveValue('Servers/Linux');
  await expect(page).toHaveURL(/[?&]ou=Servers%2FLinux(&|$)/);
  // Clear filters empties the fields (a URL change while they do not have the focus)
  await page.getByRole('button', { name: 'Reset filters' }).click();
  await expect(field).toHaveValue('');
  await expect(os).toHaveValue('');
  await expect(ou).toHaveValue('');
  // a link with a search fills the field
  await page.goto('/discovered?search=srv-02');
  await expect(page.getByTestId('discovered-search')).toHaveValue('srv-02');
});

/** The schedule section's mocks: one AD source every hour, report interval 60, probe window or none; PUTs recorded */
async function scheduleMocks(page: Page, window: unknown, saveDelayMs = 0) {
  const puts: { path: string; body: Record<string, unknown> }[] = [];
  let minutes = 60;
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/sources'), (route) => json(route, { sources: [
    { ...source, schedule_minutes: 60, last_run_at: '2020-01-01T00:00:00Z' }] }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/neighbor-groups'), (route) => json(route, { groupIds: ['g1'] }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/probes'), (route) => json(route, { enabled: true, rate: 10,
    concurrency: 20, maxRunMinutes: 240, exclude: [], inWindow: false, maxAddresses: 65536, jobs: [], window }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/neighbor-settings'), async (route) => {
    if (route.request().method() === 'PUT') {
      const body = route.request().postDataJSON();
      puts.push({ path: 'neighbor-settings', body });
      if (saveDelayMs) await new Promise((done) => setTimeout(done, saveDelayMs));
      minutes = body.reportMinutes;
    }
    return json(route, { skipInterfaces: [], defaults: [], reportMinutes: minutes });
  });
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/probe-schedules'), (route) => json(route, { schedules: [] }));
  return puts;
}

test('R6-6: the neighbor interval saves once on commit, not on every arrow key', async ({ page }) => {
  // each save answers after 700 ms: the committed choice stays shown meanwhile, and the next key steps from it
  const puts = await scheduleMocks(page, null, 700);
  await page.goto('/settings/discovery');
  const select = page.getByTestId('discovery-schedule-report');
  await expect(select).toHaveValue('60');
  await select.focus();
  for (let i = 0; i < 3; i += 1) await page.keyboard.press('ArrowDown');  // 2 h, 4 h, 8 h
  await expect(select).toHaveValue('480');
  expect(puts).toEqual([]);  // nothing saved while stepping through
  await page.keyboard.press('Tab');  // leaving it commits
  await expect.poll(() => puts.length).toBe(1);
  expect(puts[0]).toEqual({ path: 'neighbor-settings', body: { reportMinutes: 480 } });
  await expect(page.getByTestId('discovery-schedule-card').getByRole('status')).toHaveText('Agents report every 8 hours from their next policy check');
  // Enter commits too; a pause after the last key as well; a click (mouse) at once
  await select.focus();
  await page.keyboard.press('ArrowUp');
  await page.keyboard.press('Enter');
  await expect.poll(() => puts.length).toBe(2);
  expect(puts[1].body).toEqual({ reportMinutes: 240 });
  expect(await select.inputValue()).toBe('240');  // while the save runs (no waiting for its answer): not back to 8 h
  await page.keyboard.press('ArrowUp');  // still within the save: steps from 4 h to 2 h
  await expect.poll(() => puts.length, { timeout: 4000 }).toBe(3);
  expect(puts[2].body).toEqual({ reportMinutes: 120 });
  await select.selectOption('60');
  await expect.poll(() => puts.length).toBe(4);
  await expect(page.getByTestId('discovery-schedule-card').getByRole('status')).toHaveText('Agents report every hour from their next policy check');
});

test.describe('R6-2/R6-3: times in the user\'s zone, "every hour" in every language', () => {
  test.use({ timezoneId: 'Europe/Berlin' });
  test('without a probe window the queue time is midnight UTC in local time; de says stündlich', async ({ page }) => {
    await scheduleMocks(page, null);
    await page.goto('/settings/discovery');
    const window = page.getByTestId('discovery-schedule-window');
    await expect(window).toHaveText('No probe window: a recurring probe is queued at midnight UTC - 1:00 AM Europe/Berlin.');
    await expect(window).not.toContainText('00:00 UTC');
    await page.addInitScript(() => localStorage.setItem('locale', 'de'));  // after the setup's 'en'
    await page.reload();
    const schedule = page.getByTestId('discovery-schedule-card');
    await expect(schedule.getByTestId(`discovery-schedule-ad-${source.id}`)).toContainText('stündlich');
    await expect(schedule).not.toContainText('alle 1 Stunde');
    await expect(schedule.getByTestId('discovery-schedule-neighbors')).toContainText('jeder Agent innerhalb einer Stunde');
    await expect(page.getByTestId('discovery-schedule-window')).toContainText('um Mitternacht UTC eingereiht - 1:00 Europe/Berlin');
  });
});

test('R6-13: the neighbor card says the devices and agents of now, not running totals; the totals only in the details', async ({ page }) => {
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/status'), (route) => json(route, { methods: [
    { method: 'neighbor', lastRunAt: '2026-12-18T15:00:00Z', lastOkAt: '2026-12-18T15:00:00Z', ok: true, lastError: null, lastErrorAt: null,
      counts: { reports: 1543, saved: 46456, skipped: 0, filtered_broadcast: 20000, filtered_bridge: 809 }, countsSince: '2026-12-16T09:00:00Z',
      live: { devices: 112, agents: 24, windowHours: 24, window: { reports: 96, saved: 2880, filtered_broadcast: 90, filtered_bridge: 6 } } },
    { method: 'pxe', lastRunAt: '2026-12-18T15:00:00Z', lastOkAt: '2026-12-18T15:00:00Z', ok: true, lastError: null, lastErrorAt: null,
      counts: { registrations: 40, new: 3 }, countsSince: '2026-12-16T09:00:00Z',
      live: { devices: 1, windowHours: 24, window: { registrations: 1, new: 1 } } }] }));
  await page.goto('/settings/discovery');
  const card = page.getByTestId('discovery-card-neighbors');
  await expect(card).toContainText('112 devices seen by 24 agents');
  await expect(card).not.toContainText('46,456');
  await page.getByText("Show all methods", { exact: true }).click();
  const neighbor = page.getByTestId('discovery-status-neighbor');
  await expect(neighbor).toContainText('112 devices seen by 24 agents');
  await neighbor.getByText('112 devices seen by 24 agents').click();  // the details
  await expect(neighbor).toContainText('Last 24 h: 96 reports - 96 filtered: 90 broadcast');
  await expect(neighbor).toContainText('Entries processed since 12/16/2026');
  await expect(neighbor).toContainText('46,456 saved from 1,543 reports');
  const pxe = page.getByTestId('discovery-status-pxe');
  await expect(pxe).toContainText('1 device registered by network boot');
  await pxe.getByText('1 device registered by network boot').click();
  await expect(pxe).toContainText('Last 24 h: 1 registration, 1 new');
});

test.describe('R7-2: the window says since when until a whole day is counted', () => {
  test.use({ timezoneId: 'Europe/Berlin' });
  test('right after the upgrade: "Since <time>", never "Last 24 h"', async ({ page }) => {
    await page.route((url) => url.pathname.endsWith('/api/v1/discovery/status'), (route) => json(route, { methods: [
      { method: 'neighbor', lastRunAt: '2026-12-18T19:00:00Z', lastOkAt: '2026-12-18T19:00:00Z', ok: true, lastError: null, lastErrorAt: null,
        counts: { reports: 1691, saved: 50896 }, countsSince: '2026-12-16T09:00:00Z',
        live: { devices: 112, agents: 24, windowHours: 24, windowSince: '2026-12-18T17:44:00Z', window: { reports: 148, saved: 4440 } } },
      { method: 'pxe', lastRunAt: '2026-12-18T19:00:00Z', lastOkAt: '2026-12-18T19:00:00Z', ok: true, lastError: null, lastErrorAt: null,
        counts: { registrations: 40, new: 3 }, countsSince: '2026-12-16T09:00:00Z',
        live: { devices: 1, windowHours: 24, windowSince: '2026-12-18T17:44:00Z', window: { registrations: 1, new: 0 } } }] }));
    await page.goto('/settings/discovery');
    await page.getByText("Show all methods", { exact: true }).click();
    const neighbor = page.getByTestId('discovery-status-neighbor');
    await neighbor.getByText('112 devices seen by 24 agents').click();  // the details
    await expect(neighbor).toContainText(/Since 12\/18\/2026,? 6:44\s?PM: 148 reports/);
    await expect(neighbor).not.toContainText('Last 24 h');
    const pxe = page.getByTestId('discovery-status-pxe');
    await pxe.getByText('1 device registered by network boot').click();
    await expect(pxe).toContainText(/Since 12\/18\/2026,? 6:44\s?PM: 1 registration, 0 new/);
    await expect(pxe).not.toContainText('Last 24 h');
  });
});

test('R7-1: the OS name filter sends what the row shows ("Ubuntu 16.04") to the list and the CSV export', async ({ page }) => {
  // a neighbor row: no AD operatingSystem, its OS from the classification (the row shows "Ubuntu 16.04")
  const neighbor = { ...row, key: 'host:00000000-0000-0000-0000-0000000000f7', id: '00000000-0000-0000-0000-0000000000f7',
    source: 'neighbor', sources: ['neighbor'], hostname: null, fqdn: null, ip: '10.0.0.77', os_name: null, eol: null,
    classification: { ...row.classification, os: { name: 'Ubuntu', release: '16.04', product: 'ubuntu' } } };
  const listed: string[] = [];
  const exported: string[] = [];
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => {
    const os = new URL(route.request().url()).searchParams.get('os_name');
    listed.push(os ?? '');
    // the server's rule (discovered.os_text_value + OS_TEXT): lower case, spaces as one, AD's OS or name + release
    const shown = 'ubuntu 16.04';
    const match = !os || shown.includes(os.toLowerCase().split(/\s+/).filter(Boolean).join(' '));
    return json(route, { rows: match ? [neighbor] : [], total: match ? 1 : 0 });
  });
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered/export'), (route) => {
    exported.push(new URL(route.request().url()).searchParams.get('os_name') ?? '');
    return route.fulfill({ status: 200, body: '\uFEFFkey\r\n', headers: { 'Content-Type': 'text/csv; charset=utf-8',
      'Content-Disposition': 'attachment; filename=discovered.csv' } });
  });
  await page.goto('/discovered');
  const os = page.getByTestId('discovered-os-name');
  await os.click();
  await os.pressSequentially('Ubuntu 16.04');
  await expect(page).toHaveURL(/[?&]os_name=Ubuntu(\+|%20)16\.04(&|$)/);
  await expect.poll(() => listed.at(-1)).toBe('Ubuntu 16.04');
  const table = page.getByRole('table');
  await expect(table).toContainText('Ubuntu 16.04');
  await expect(table).toContainText('10.0.0.77');
  const download = page.waitForEvent('download');
  await page.getByTestId('discovered-export').click();
  await download;
  expect(exported).toEqual(['Ubuntu 16.04']);  // the export filters by the same text
});
