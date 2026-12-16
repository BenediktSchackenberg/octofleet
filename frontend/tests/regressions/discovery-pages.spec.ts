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
    return json(route, {});
  });
}

const backLink = (page: import('@playwright/test').Page) =>
  page.getByRole('main').getByRole('link', { name: 'Settings', exact: true }).first();

test('discovery settings: back link, sections, examples, readable last error', async ({ page }) => {
  await page.goto('/settings/discovery');
  await expect(page.getByRole('heading', { level: 1, name: 'Discovery settings' })).toBeVisible();
  await expect(backLink(page)).toHaveAttribute('href', '/settings');
  // painless first: neighbor and probe need nothing, AD and push need setup - each with its own accounts
  await expect(page.getByRole('heading', { level: 2 })).toHaveText(
    ['Status', 'Reference data', 'Classification rules', 'Ignore rules', 'Passive neighbor discovery', 'Active subnet probe', 'Active Directory', 'Client push']);
  // the snapshot in use, and why: the sync failed
  await expect(page.getByTestId('discovery-data-oui-source')).toHaveText(
    /^Bundled snapshot of .* - the sync failed: timeout reaching https:\/\/standards-oui\.ieee\.org\.$/);
  await expect(page.getByTestId('discovery-data-eol-source')).toHaveText(/^From endoflife\.date, synced .* \(288 entries\)\.$/);
  await expect(page.getByTestId('discovery-eol-override-ubuntu-16.04')).toContainText('Example contract');
  await expect(page.getByTestId('discovery-intro')).toContainText('need nothing but a switch');
  await expect(page.getByTestId('discovery-ad').getByRole('heading', { level: 3 })).toHaveText(['Read accounts', 'Trusted certificates', 'Sources']);
  await expect(page.getByTestId('discovery-push').getByRole('heading', { level: 3 })).toHaveText(['Which way to install agents', 'Installation accounts (SSH)', 'Trusted host keys', 'Agents removed or lost', 'Agent installations']);
  // Linux push is no longer marked untested; Windows push stays unavailable
  await expect(page.getByTestId('discovery-push')).not.toContainText('not yet tested');
  await expect(page.getByTestId('discovery-push')).toContainText('Windows push is not available');
  // the Client push section starts with which way to install agents; the account form repeats it in one line
  const ways = page.getByTestId('discovery-install-ways');
  await expect(ways.getByRole('heading')).toHaveText('Which way to install agents');
  await expect(ways.getByTestId('discovery-install-ways-few')).toContainText('A few hosts, by hand');
  await expect(ways.getByTestId('discovery-install-ways-tool')).toContainText('Ansible, Puppet, Salt, Intune, ConfigMgr, GPO or cloud-init');
  await expect(ways.getByTestId('discovery-install-ways-push')).toContainText('Never worth preparing hosts one by one');
  // two columns of sentences: they wrap, nothing is cut off at 1280 px
  await page.setViewportSize({ width: 1280, height: 800 });
  expect(await ways.locator('table').evaluate((table) => table.scrollWidth <= table.parentElement!.clientWidth)).toBe(true);
  const firstBox = async (id: string) => (await page.getByTestId(id).boundingBox())!.y;
  expect(await firstBox('discovery-install-ways')).toBeLessThan(await firstBox('discovery-ssh-accounts'));
  // Add sits in the section's header, next to its table; the form is a dialog, not at the page's end
  const add = page.getByTestId('discovery-ssh-account-add');
  expect((await add.boundingBox())!.y).toBeLessThan(await firstBox('discovery-ssh-accounts') + 40);
  await add.click();
  await expect(page.getByRole('dialog', { name: 'Add SSH account' })).toBeVisible();
  const hint = page.getByTestId('discovery-ssh-account-form').getByTestId('discovery-install-ways-hint');
  await expect(hint).toContainText('Client push pays off only when an account already exists on the targets');
  await hint.getByRole('link', { name: 'Which way to install agents' }).click();
  await expect(page).toHaveURL(/#discovery-install-ways$/);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByTestId('discovery-ad-experimental')).toContainText('Experimental');
  await expect(page.getByTestId('discovery-ad-accounts').getByTestId(`discovery-account-${account.id}`)).toBeVisible();
  await expect(page.getByTestId('discovery-ssh-accounts-empty')).toHaveText(/No SSH accounts yet/);
  await expect(page.getByTestId('discovery-ad').getByLabel('Test against (host)')).toHaveAttribute('placeholder', 'dc01.example.com');
  await page.getByTestId('discovery-ad-account-add').click();
  await expect(page.getByTestId('discovery-ad-account-form').getByLabel('Username')).toHaveAttribute('placeholder', 'svc-octofleet@example.com');
  await page.keyboard.press('Escape');
  await page.getByTestId('discovery-ssh-account-add').click();
  await expect(page.getByTestId('discovery-ssh-account-form').getByLabel('Username')).toHaveAttribute('placeholder', 'octofleet-push');
  await page.keyboard.press('Escape');
  await expect(page.getByLabel('AD domain')).toHaveAttribute('placeholder', 'example.com');
  await expect(page.getByLabel('Pin one domain controller')).toHaveAttribute('placeholder', 'dc01.example.com');
  await expect(page.getByTestId('discovery-source-dc')).toHaveText('answered by dc02.example.com');
  await expect(page.getByLabel('Base DNs')).toHaveAttribute('placeholder', /OU=Workstations,DC=example,DC=com/);
  await expect(page.getByLabel('Additional LDAP filter')).toHaveAttribute('placeholder', '(operatingSystem=Windows*)');
  await expect(page.locator('section[data-testid="discovery-probes"]').getByLabel('Subnet', { exact: true })).toHaveAttribute('placeholder', '10.0.0.0/24');
  await expect(page.getByTestId(`discovery-source-result-${source.id}`).locator('div')).toHaveText(
    ['58 computers - full scan, 10 s', 'dc02.example.com - 3 new, 1 removed']);
  await expect(page.getByTestId('discovery-source-error')).toContainText('closed the TLS handshake');
  // a skipped DC is named with its reason; a DC without a certificate links the no-CA way (docs section (c))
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
  await expect(page.getByText('No groups yet.', { exact: false })).toBeVisible();
  await expect(page.getByText('No probes yet.')).toBeVisible();
});

test('discovery account edit keeps the password when the field stays empty', async ({ page }) => {
  await page.goto('/settings/discovery');
  await page.getByRole('button', { name: `Edit ${account.name}` }).click();
  await expect(page.getByText('Leave empty to keep the stored password.')).toBeVisible();
  await page.getByTestId('discovery-ad').getByLabel('Name').first().fill('AD reader');
  await page.getByRole('button', { name: 'Save account' }).click();
  await expect.poll(() => patched).toEqual({ name: 'AD reader', username: account.username, scope: null });
});

test('an AD source can be edited in full', async ({ page }) => {
  await page.goto('/settings/discovery');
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
  await expect(page.getByTestId('discovered-no-account')).toContainText('Settings -> Discovery');
  await page.goto('/settings/discovery');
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
  const release = await holdBack(page, {
    '/discovery/credentials': { credentials: [account, sshAccount] }, '/discovery/sources': { sources: [source] },
    '/discovery/probes': { enabled: true, jobs: [probe] }, '/groups': { groups: [group] },
    '/discovery/neighbor-groups': { groupIds: [group.id] }, '/discovery/trusted-certificates': { certificates: [certificate] },
    '/client-push/jobs': { jobs: [job] }, '/discovery/status': { methods: [] }, '/discovery/rules': ruleList,
    '/discovery/ignore-rules': { rules: [ignoreRule] },
    '/client-push/host-keys/summary': { counts: { hand: 1, imported: 0, ca: 1, revoked: 0 }, trusted: 2, revoked: 0, total: 2, mismatchJobs: 0, mismatchDays: 7 },
  });
  await page.goto('/settings/discovery');
  for (const list of ['discovery-ad-accounts', 'discovery-ssh-accounts', 'discovery-certificates', 'discovery-sources',
    'discovery-groups', 'discovery-probes', 'settings-push-jobs', 'discovery-status', 'discovery-rules', 'discovery-ignore-rules']) {
    await expect(page.getByTestId(`${list}-loading`)).toHaveText('Loading...');
  }
  await expect(page.getByLabel('Allow subnet probes')).toBeDisabled();
  release();
  await expect(page.getByTestId(`discovery-account-${account.id}`)).toBeVisible();
  await expect(page.getByTestId(`discovery-source-${source.id}`)).toBeVisible();
  await expect(page.getByLabel(group.name)).toBeChecked();
  await expect(page.getByRole('cell', { name: probe.cidr })).toBeVisible();
  await expect(page.getByTestId(`push-job-${job.id}`)).toBeVisible();
  await expect(page.getByTestId('discovery-host-keys-line')).toHaveText('2 trusted host keys, 0 revoked - Manage');
  await expect(page.getByTestId(`discovery-rule-${adminRule.id}`)).toContainText('Example appliances');
  await expect(page.getByTestId(`discovery-rule-${shippedRule.id}`)).toContainText('Shipped');
  await expect(page.getByTestId(`discovery-ignore-rule-${ignoreRule.id}`)).toContainText(
    'Example labin 10.50.0.0/16, named lab-*, seen by Neighbor');
  // no method has run yet: that is a real empty state, shown only after the answer
  expect(await emptySeen(page)).toEqual(['discovery-status-empty']);
});

test('discovery settings: a failed load says so instead of "No accounts yet"', async ({ page }) => {
  await page.route('**/discovery/credentials', (route) => json(route, { detail: 'database unavailable' }, 503));
  await page.goto('/settings/discovery');
  await expect(page.getByTestId('discovery-ad-accounts-error')).toHaveText('Could not load: database unavailable');
  await expect(page.getByTestId('discovery-ssh-accounts-error')).toBeVisible();
  await expect(page.getByTestId('discovery-ad-accounts-empty')).toHaveCount(0);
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
  await expect(hostRow).toContainText('first ');
  await expect(hostRow.getByTestId(`push-state-${job.id}`)).toContainText('Host key needs approval');
  await expect(hostRow.getByTestId(`push-state-${job.id}`)).toContainText('SHA256:ExampleFingerprint');
  await expect(hostRow.getByRole('button', { name: 'Approve SSH host key' })).toBeVisible();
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
    '/settings/discovery?ruleEvidence=pxe_model&ruleValue=X1#discovery-rules');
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
  await line.getByRole('button', { name: 'Ignore' }).click();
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
  await page.goto('/settings/discovery');
  const block = page.getByTestId('discovery-certificates');
  await expect(block.getByTestId('discovery-certificates-empty')).toHaveText(/only public CAs are trusted/);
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
  await page.goto('/settings/discovery');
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
  await page.goto('/settings/discovery');
  await expect(page.getByTestId(`discovery-source-result-${source.id}`).locator('div').first()).toHaveText(
    '1 computer - full scan, 10 s');
});

test('discovery settings: three trust cases, a pinned DC certificate that expires soon is amber', async ({ page }) => {
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/trusted-certificates'),
    (route) => json(route, { certificates: [pinnedCertificate] }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/sources'),
    (route) => json(route, { sources: [{ ...source, last_dc: 'dc02.example.com', certificate_expires: pinnedCertificate.notAfter }] }));
  await page.goto('/settings/discovery');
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
    lastOkAt: '2026-12-15T08:00:00Z', counts: {}, ok: false, lastErrorAt: '2026-12-16T08:00:00Z',
    lastError: "certificate not trusted (self-signed: CN=dc01.example.com) - paste this DC's certificate under Trusted certificates" },
  { method: 'ptr', lastRunAt: '2026-12-16T08:10:00Z', lastOkAt: null, ok: false, lastErrorAt: '2026-12-16T08:10:00Z',
    lastError: 'every lookup failed: timeout', counts: { total: 3, named: 0, nxdomain: 0, failed: 3, reasons: { timeout: 3 }, resolverDown: 'timeout' } },
  { method: 'probe', lastRunAt: '2026-12-16T08:10:00Z', lastOkAt: '2026-12-16T08:10:00Z', ok: true, lastError: null, lastErrorAt: null,
    counts: { cidr: '10.0.0.0/24', hits: 21, addresses: 256 } },
  { method: 'ssh_banner', lastRunAt: '2026-12-16T08:10:00Z', lastOkAt: '2026-12-16T08:10:00Z', ok: true, lastError: null, lastErrorAt: null,
    counts: { total: 17, banner: 15, timeout: 2, reset: 0 } },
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
  await expect(page.getByTestId('discovery-status-ptr')).toContainText('0 of 3 named, 0 without PTR record, 3 lookups failed (3 timeout)');
  await expect(page.getByTestId('discovery-status-probe')).toContainText('10.0.0.0/24: 21 of 256 addresses answered');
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
  await page.goto('/settings/discovery');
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
    /^AD source Example domain failed: certificate not trusted .* see Settings -> Discovery$/,
    /^Reverse DNS failed: every lookup failed: timeout see Settings -> Discovery$/]);
  await expect(failures.getByRole('link').first()).toHaveAttribute('href', '/settings/discovery');
  // the resolver is down: the rows do not repeat it
  await expect(page.getByTestId(`discovered-row-${probeRow.key}`).getByTestId('discovered-evidence')).toHaveText(['SSH banner: SSH-2.0-mpSSH_0.2.1']);
  await expect(page.getByTestId(`discovered-row-${silentRow.key}`).getByTestId('discovered-evidence')).toHaveText(
    ['no PTR record', 'SSH port open, no banner (timeout)']);
  await expect(page.getByTestId(`discovered-row-${probeRow.key}`).getByTestId('discovered-vendor')).toHaveText('Super Micro Computer, Inc.');
  await expect(page.getByTestId(`discovered-row-${probeRow.key}`)).toContainText('ac:1f:6b:00:00:01');
  await expect(page.getByTestId(`discovered-row-${silentRow.key}`).getByTestId('discovered-vendor')).toHaveText(/locally administered/);
});

test('discovery settings: "Add rule from this" starts the rule form from the evidence and shows what matches', async ({ page }) => {
  const posted: unknown[] = [];
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/rules/test'), (route) =>
    json(route, { matches: [], patternMatches: true }));
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/rules'), (route) => {
    if (route.request().method() === 'POST') { posted.push(route.request().postDataJSON()); return json(route, adminRule, 201); }
    return json(route, ruleList);
  });
  await page.goto('/settings/discovery?ruleEvidence=ssh_banner&ruleValue=SSH-2.0-OpenSSH_9.9#discovery-rules');
  await expect(page.getByTestId('discovery-rule-form').getByLabel('Pattern')).toHaveValue('^SSH-2\\.0-OpenSSH_9\\.9$');
  await expect(page.getByTestId('discovery-rule-preview')).toContainText('The pattern matches the example. No rule matches it now.');
  const form = page.getByTestId('discovery-rule-form');
  await form.getByLabel('Kind', { exact: true }).selectOption('appliance');
  await form.getByLabel('Name').fill('Example appliances');
  await form.getByRole('button', { name: 'Add rule' }).click();
  await expect.poll(() => posted).toEqual([{ evidence: 'ssh_banner', pattern: '^SSH-2\\.0-OpenSSH_9\\.9$', kind: 'appliance',
    confidence: 'high', name: 'Example appliances', osName: null }]);
});

test('discovered: a row hidden by an ignore rule names the rule and has no Restore', async ({ page }) => {
  const byRule = { ...row, push: null, ignored: true, ignored_rule: { id: ignoreRule.id, name: 'Example lab' } };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [byRule], total: 1 }));
  await page.goto('/discovered?ignored=1');
  const shown = page.getByTestId(`discovered-row-${row.key}`);
  await expect(shown.getByTestId('discovered-ignored')).toHaveText('ignored by rule Example lab');
  await expect(shown.getByRole('button', { name: 'Restore' })).toHaveCount(0);
});

test('discovery settings: an ignore rule needs a condition and is sent with what was set', async ({ page }) => {
  const posted: unknown[] = [];
  await page.route((url) => url.pathname.endsWith('/api/v1/discovery/ignore-rules'), (route) => {
    if (route.request().method() === 'POST') { posted.push(route.request().postDataJSON()); return json(route, ignoreRule, 201); }
    return json(route, { rules: [] });
  });
  await page.goto('/settings/discovery');
  const form = page.getByTestId('discovery-ignore-rule-form');
  await form.getByLabel('Name', { exact: true }).fill('Example lab');
  await expect(form.getByRole('button', { name: 'Add ignore rule' })).toBeDisabled();
  await form.getByLabel('Subnet').fill('10.50.0.0/16');
  await form.getByLabel('Kind').selectOption('printer');
  await form.getByRole('button', { name: 'Add ignore rule' }).click();
  await expect.poll(() => posted).toEqual([{ name: 'Example lab', cidr: '10.50.0.0/16', namePattern: null, kind: 'printer', source: null }]);
});

test('discovered: the OU column shows the OU path with the full DN on hover; text filters have labels and examples', async ({ page }) => {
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
  await expect(shown.getByTestId('discovered-member')).toHaveText([
    'Also seen by Neighbor: 10.0.0.21, 02:a7:00:00:00:f5 - ignored there', 'Also seen by Probe: 10.0.0.21']);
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
  await expect(cell.getByTestId('discovered-os-line')).toHaveText(/^OS: Linux \(medium\) - Debian OpenSSH package/);
  await page.getByTestId('discovered-type').selectOption('vm');
  await expect.poll(() => asked.at(-1)).toContain('device_type=vm');
  await expect(page).toHaveURL(/type=vm/);
  await expect(page).toHaveURL(/os=linux/);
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
  await page.goto('/settings/discovery');
  const block = page.getByTestId('discovery-fingerprint');
  await expect(block.getByTestId('discovery-fingerprint-ids')).toContainText('this is a port scan from the Octofleet server');
  await expect(block.getByLabel('Fingerprint probed subnets')).not.toBeChecked();
  await expect(block.getByTestId('discovery-fingerprint-ports')).toHaveText(/443\/tcp.*623\/udp/);
  await expect(block.getByTestId('discovery-fingerprint-snmp-state')).toHaveText('An SNMP 2c account is set.');
  await expect(block.getByLabel('Community')).toHaveValue('');
  await block.getByLabel('Fingerprint probed subnets').check();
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
  await page.goto('/settings/discovery');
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
  page.once('dialog', (dialog) => void dialog.accept());
  await old.getByRole('button', { name: 'Switch to a key' }).click();
  await expect.poll(() => rotated).toBe(true);
  // a new SSH account has no password field: it gets a key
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
  await page.goto('/settings/discovery');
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
  await page.goto('/settings/discovery');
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
  await page.goto('/settings/discovery');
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
    await page.goto('http://srv-01.example.com:3107/settings/discovery');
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
  await page.goto('/settings/discovery');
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
  await page.goto('/settings/discovery');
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
  await page.goto('/settings/discovery');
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
  await page.goto('/settings/discovery');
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
  await page.goto('/settings/discovery');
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
  await expect(mismatch.getByRole('link')).toHaveAttribute('href', `/settings/discovery?job=${stoppedJob.id}#discovery-push`);
  const revoked = page.getByTestId('discovery-host-keys-counts').getByTestId('discovery-host-keys-revokedJobs');
  await expect(revoked).toHaveText(' - 4 jobs stopped by a revoked key in the last 7 days');
  await expect(revoked.getByRole('link')).toHaveAttribute('href', '/settings/discovery?stopped=revoked#discovery-push');
  await mismatch.getByRole('link').click();
  await expect(page.getByTestId('push-job-detail')).toBeVisible();
  await expect(page.getByTestId('push-job-detail').getByRole('heading', { name: 'Installation on srv-01.example.com' })).toBeVisible();
  await page.goto('/settings/discovery?stopped=revoked#discovery-push');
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
  await page.goto('/settings/discovery');
  await expect(page.getByTestId(`push-state-${removed.id}`).getByTestId('push-access')).toHaveText('Access removed: the key line is gone from the target');
  await expect(page.getByTestId(`push-state-${failed.id}`).getByTestId('push-access')).toHaveText(failed.access_error);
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
  await page.goto('/settings/discovery');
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

test('trust on first use is off by default, says its risk and asks before it goes on', async ({ page }) => {
  const keyAccount = { ...sshAccount, auth: 'key', keyFrom: ['192.0.2.4'], trustFirstUse: false };
  let patched: { trustFirstUse?: boolean } | null = null;
  await page.route((url) => url.pathname.endsWith('/discovery/credentials'), (route) =>
    json(route, { credentials: [{ ...keyAccount, trustFirstUse: !!patched?.trustFirstUse }] }));
  await page.route((url) => url.pathname.endsWith(`/discovery/credentials/${keyAccount.id}`), (route) => {
    patched = route.request().postDataJSON();
    return json(route, { ...keyAccount, trustFirstUse: true });
  });
  const confirms: string[] = [];
  page.on('dialog', (dialog) => { confirms.push(dialog.message()); void dialog.accept(); });
  await page.goto('/settings/discovery');
  const setting = page.getByTestId(`discovery-first-use-${keyAccount.id}`);
  await expect(setting.getByRole('checkbox')).not.toBeChecked();
  await expect(setting).toContainText('whoever impersonates a host at the first connection gets a root push');
  await setting.getByRole('checkbox').click(); // it shows the saved state, after the account list was read again
  await expect.poll(() => patched).toEqual({ trustFirstUse: true });
  await expect(setting.getByRole('checkbox')).toBeChecked();
  expect(confirms[0]).toContain('Whoever impersonates a host at that moment gets the agent installed as root');
});

test('waiting installations: the Discovered row follows its job to the approval, the bell and Tasks lead to the dialog', async ({ page }) => {
  let stage = 0;
  const queued = { ...job, status: 'queued', step: 'queued', host_fingerprint: null };
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) =>
    json(route, { rows: [{ ...row, push: stage === 0 ? queued : job }], total: 1 }));
  await page.route((url) => url.pathname.endsWith('/client-push/waiting'), (route) =>
    json(route, { count: 2, jobs: [{ id: job.id, target: 'srv-01.example.com', fingerprint: job.host_fingerprint, since: job.updated_at },
      { id: '00000000-0000-0000-0000-0000000000f9', target: 'srv-02.example.com', fingerprint: 'SHA256:Other', since: job.updated_at }] }));
  await page.route((url) => url.pathname.endsWith('/client-push/jobs'), (route) => json(route, { jobs: [job] }));
  await page.goto('/discovered');
  const state = page.getByTestId(`push-state-${job.id}`);
  await expect(state.getByTestId('push-state-text')).toHaveText('Queued');
  stage = 1; // the worker read the key: the row says so without a reload of the page
  await expect(state.getByTestId('push-state-text')).toHaveText('Host key needs approval', { timeout: 15000 });
  await expect(state).toContainText('SHA256:ExampleFingerprint');
  await expect(state.getByTestId('push-approve-host-key')).toBeVisible();

  // the bell: one entry, to the oldest job's approval dialog
  await page.getByRole('button').filter({ has: page.locator('svg.lucide-bell') }).first().click();
  const entry = page.getByTestId('notifications-host-key-waiting');
  await expect(entry).toHaveText('2 installations wait for a host key approval');
  await entry.click();
  await expect(page).toHaveURL(new RegExp(`/settings/discovery\\?approve=${job.id}#discovery-push$`));
  await expect(page.getByTestId('push-host-key-dialog')).toBeVisible();

  // Tasks: the same entry
  await page.goto('/tasks');
  const task = page.getByRole('link', { name: 'Host key approval' });
  await expect(task).toHaveAttribute('href', `/settings/discovery?approve=${job.id}#discovery-push`);
  await expect(page.getByText('srv-01.example.com, srv-02.example.com')).toBeVisible();
});

test('a job that was never approved reads "Expired: host key never approved"', async ({ page }) => {
  const expired = { ...job, status: 'failed', step: 'host_key_expired', error: 'Expired: the host key was never approved' };
  await page.route((url) => url.pathname.endsWith('/client-push/jobs'), (route) => json(route, { jobs: [expired] }));
  await page.goto('/settings/discovery');
  const state = page.getByTestId(`push-state-${job.id}`);
  await expect(state.getByTestId('push-state-text')).toHaveText('Expired: host key never approved');
  await expect(state.getByTestId('push-approve-host-key')).toHaveCount(0);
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
  let asked = '';
  page.once('dialog', (dialog) => { asked = dialog.message(); void dialog.dismiss(); });
  await line.getByRole('button', { name: 'Reinstall' }).click();
  await expect.poll(() => asked).toBe('Install the agent again on srv-02 with the account Linux install (octo-install)?');
  expect(calls).toEqual([]);  // declined: nothing started
  page.once('dialog', (dialog) => void dialog.accept());
  await line.getByRole('button', { name: 'Reinstall' }).click();
  await expect.poll(() => calls[0]).toBe(`POST /api/v1/without-agent/${lost.evidence.host}/push `
    + '{"credentialId":"00000000-0000-0000-0000-0000000000a2","transport":"ssh","reinstall":true}');
});

test('discovery settings: lost-agent detection after 3 days by default, can be switched off', async ({ page }) => {
  let saved: unknown = null;
  await page.route((url) => url.pathname.endsWith('/discovery/agent-presence'), async (route) => {
    if (route.request().method() === 'PUT') {
      saved = route.request().postDataJSON();
      return json(route, { lostDays: null, notifyBell: true, defaultLostDays: 3, lost: 0 });
    }
    return json(route, { lostDays: 3, notifyBell: true, defaultLostDays: 3, lost: 2 });
  });
  await page.goto('/settings/discovery');
  const block = page.getByTestId('discovery-agent-presence');
  await expect(block.getByLabel('Days')).toHaveValue('3');
  // away is not lost: the help says only a device still seen on the network while its agent is silent counts
  await expect(block).toContainText('A device that is away - on vacation, switched off, out of the office - is not lost');
  await expect(block.getByTestId('discovery-agent-presence-count')).toHaveText('Lost now: 2');
  await block.getByRole('checkbox', { name: 'Off' }).click();
  await expect(block.getByLabel('Days')).toBeDisabled();
  await block.getByRole('button', { name: 'Save' }).click();
  await expect.poll(() => saved).toEqual({ lostDays: null, notifyBell: true });
  await expect(block.getByTestId('discovery-agent-presence-count')).toHaveText('Lost now: 0');
  // the bell notification (L1) is on by default and can be switched off with the days
  await block.getByRole('checkbox', { name: 'Off' }).click();
  await expect(block.getByTestId('discovery-agent-presence-bell')).toBeChecked();
  await block.getByTestId('discovery-agent-presence-bell').click();
  await block.getByRole('button', { name: 'Save' }).click();
  await expect.poll(() => saved).toEqual({ lostDays: 3, notifyBell: false });
});

test('a lost agent shows in the bell with its whole message and links its node (L1, no alert rule needed)', async ({ page }) => {
  const node = '00000000-0000-0000-0000-0000000000c1';
  const message = 'Agent lost: srv-05.example.com is on the network, its agent stopped reporting (last contact 2026-12-14 08:05 UTC)';
  await page.route((url) => url.pathname.endsWith('/api/v1/alert-history'), (route) => json(route, [
    { id: '00000000-0000-0000-0000-0000000000c2', rule_id: null, channel_id: null, event_type: 'agent_lost', status: 'sent',
      event_data: { message, hostname: 'srv-05.example.com', node, bell: true }, created_at: new Date(Date.now() - 5 * 60000).toISOString() },
  ]));
  await page.goto('/settings/discovery');
  await page.getByTestId('notifications-bell').click();
  const item = page.getByTestId('notification-agent_lost');
  await expect(item).toContainText(message);  // not "agent_lost", and not cut
  await expect(item).toContainText('5 min');
  await expect(item.getByRole('link')).toHaveAttribute('href', `/nodes/${node}`);
});

test('a refused host key offers Check host keys, not a retry that fails again; Retry comes back after a decision', async ({ page }) => {
  const refused = { ...row, push: { ...job, status: 'failed', step: 'host_key_mismatch', error: 'The host key does not match',
    trust_changed: false } };
  let current = refused;
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [current], total: 1 }));
  const queries: string[] = [];
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys'), (route) => {
    queries.push(new URL(route.request().url()).searchParams.get('search') ?? '');
    return json(route, { total: 0, keyTypes: [], rows: [] });
  });
  await page.route((url) => url.pathname.endsWith('/client-push/host-keys/summary'), (route) =>
    json(route, { counts: { hand: 0, imported: 0, ca: 0, revoked: 0 }, total: 0, mismatchJobs: 1, mismatchDays: 7 }));
  await page.goto('/discovered');
  const state = page.getByTestId(`push-state-${job.id}`);
  await expect(state.getByTestId('push-check-host-keys')).toHaveText(/^Check host keys/);
  await expect(state.getByRole('button', { name: 'Retry now' })).toHaveCount(0);
  await expect(state.getByTestId('push-check-host-keys')).toHaveAttribute('href', '/settings/discovery/host-keys?search=srv-01.example.com');
  current = { ...refused, push: { ...refused.push, trust_changed: true } };
  await page.reload();
  await expect(state.getByRole('button', { name: 'Retry now' })).toBeVisible();
  await expect(state.getByTestId('push-check-host-keys')).toHaveCount(0);
  await page.goto('/settings/discovery/host-keys?search=srv-01.example.com');
  await expect(page.getByTestId('discovery-host-keys-search')).toHaveValue('srv-01.example.com');
  await expect.poll(() => queries.at(-1)).toBe('srv-01.example.com');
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
  await page.goto('/settings/discovery');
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

test('Cancel install: an open install is cancelled after the app confirm naming the host; a cancelled job offers no Retry', async ({ page }) => {
  const waiting = { ...row, push: { ...job } };
  let current: object = waiting;
  const calls: string[] = [];
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered'), (route) => json(route, { rows: [current], total: 1 }));
  await page.route((url) => url.pathname.endsWith(`/client-push/jobs/${job.id}/cancel`), (route) => {
    calls.push(route.request().method());
    current = { ...waiting, push: { ...job, status: 'cancelled', step: 'cancelled', error: 'Cancelled by admin' } };
    return json(route, { id: job.id, status: 'cancelled' });
  });
  await page.goto('/discovered');
  const state = page.getByTestId(`push-state-${job.id}`);
  await state.getByTestId('push-cancel').click();
  const confirm = page.getByTestId('push-cancel-confirm');
  await expect(confirm).toContainText('Cancel the install on srv-01.example.com?');
  await expect(confirm).toContainText('its one-use enrollment token revoked');
  await confirm.getByTestId('push-cancel-confirm-cancel').click();
  expect(calls).toEqual([]);  // declined: nothing sent
  await state.getByTestId('push-cancel').click();
  await confirm.getByTestId('push-cancel-confirm-confirm').click();
  await expect.poll(() => calls).toEqual(['POST']);
  await expect(state.getByTestId('push-state-text')).toHaveText('Cancelled');
  // a deliberate cancel is not shown as an error: its reason is not red
  await expect(state.getByTestId('push-state-error')).toHaveText('Cancelled by admin');
  await expect(state.getByTestId('push-state-error').locator('span')).not.toHaveClass(/text-red/);
  await expect(state.getByTestId('push-cancel')).toHaveCount(0);
  await expect(state.getByRole('button', { name: 'Retry now' })).toHaveCount(0);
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
  await page.goto('/settings/discovery');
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
  // Settings -> Discovery: the account form opened and closed twice, a job's Details opened and closed - then Delete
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
  await page.goto('/settings/discovery');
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
  const state = page.getByTestId(`push-state-${open.id}`);
  await state.getByTestId('push-cancel').click();
  await clickOnTop(page, page.getByTestId('push-cancel-confirm-cancel'));
  await state.getByTestId('push-details').click();
  await expect(page.getByTestId('push-job-detail')).toBeVisible();
  await page.keyboard.press('Escape');
  await state.getByTestId('push-cancel').click();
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
  await page.goto('/settings/discovery');
  const sudoers = page.getByTestId(`discovery-key-sudoers-${first.id}`);
  await expect(sudoers).toContainText('The sudoers line goes to /etc/sudoers.d/octofleet-push - one file per user name, not per account');
  await expect(sudoers).toContainText('Also uses it: Site B.');
  await page.getByTestId('discovery-key-account').selectOption(other.id);
  await expect(page.getByTestId(`discovery-key-line-${other.id}`)).toHaveText(other.keyLine);
  await expect(page.getByTestId(`discovery-key-sudoers-${other.id}`)).toContainText('/etc/sudoers.d/svc-lab');
  await expect(page.getByTestId(`discovery-key-sudoers-${other.id}`)).not.toContainText('Also uses it');
});

test('R6-9: the install form says Loading accounts until they arrive, then offers them', async ({ page }) => {
  const second = { ...sshAccount, id: '00000000-0000-0000-0000-0000000000a3', name: 'Linux install 2' };
  const release = await holdBack(page, { '/discovery/credentials': { credentials: [sshAccount, second] } });
  await page.goto('/settings/discovery');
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
