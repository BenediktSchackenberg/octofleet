import { test, expect, type Route } from '@playwright/test';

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
    if (path.endsWith('/groups')) return json(route, { groups: [] });
    return json(route, {});
  });
});

const backLink = (page: import('@playwright/test').Page) =>
  page.getByRole('main').getByRole('link', { name: 'Settings', exact: true }).first();

test('discovery settings: back link, sections, examples, readable last error', async ({ page }) => {
  await page.goto('/settings/discovery');
  await expect(page.getByRole('heading', { level: 1, name: 'Discovery settings' })).toBeVisible();
  await expect(backLink(page)).toHaveAttribute('href', '/settings');
  // painless first: neighbor and probe need nothing, AD and push need setup - each with its own accounts
  await expect(page.getByRole('heading', { level: 2 })).toHaveText(
    ['Passive neighbor discovery', 'Active subnet probe', 'Active Directory', 'Client push']);
  await expect(page.getByTestId('discovery-intro')).toContainText('need nothing but a switch');
  await expect(page.getByTestId('discovery-ad').getByRole('heading', { level: 3 })).toHaveText(['Read accounts', 'Trusted certificates', 'Sources']);
  await expect(page.getByTestId('discovery-push').getByRole('heading', { level: 3 })).toHaveText(['Installation accounts (SSH)', 'Agent installations']);
  await expect(page.getByTestId('discovery-ad-experimental')).toContainText('Experimental');
  await expect(page.getByTestId('discovery-ad-accounts').getByTestId(`discovery-account-${account.id}`)).toBeVisible();
  await expect(page.getByTestId('discovery-ssh-accounts-empty')).toHaveText(/No SSH accounts yet/);
  await expect(page.getByTestId('discovery-ad').getByLabel('Test against (host)')).toHaveAttribute('placeholder', 'dc01.example.com');
  await expect(page.getByTestId('discovery-ad').getByLabel('Username')).toHaveAttribute('placeholder', 'svc-octofleet@example.com');
  await expect(page.getByTestId('discovery-push').getByLabel('Username')).toHaveAttribute('placeholder', 'octo-install');
  await expect(page.getByLabel('AD domain')).toHaveAttribute('placeholder', 'example.com');
  await expect(page.getByLabel('Pin one domain controller')).toHaveAttribute('placeholder', 'dc01.example.com');
  await expect(page.getByTestId('discovery-source-dc')).toHaveText('answered by dc02.example.com');
  await expect(page.getByLabel('Base DNs')).toHaveAttribute('placeholder', /OU=Workstations,DC=example,DC=com/);
  await expect(page.getByLabel('Additional LDAP filter')).toHaveAttribute('placeholder', '(operatingSystem=Windows*)');
  await expect(page.getByLabel('Subnet', { exact: true })).toHaveAttribute('placeholder', '10.0.0.0/24');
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
const job = { id: '00000000-0000-0000-0000-0000000000f2', host_id: '00000000-0000-0000-0000-0000000000f1',
  hostname: 'srv-01', fqdn: 'srv-01.example.com', ip: null, transport: 'ssh', status: 'awaiting_host_key',
  step: 'host_key_approval', attempt: 1, error: null, host_fingerprint: 'SHA256:ExampleFingerprint',
  created_at: '2026-12-15T08:05:00Z', updated_at: '2026-12-15T08:06:00Z' };
const row = { key: 'host:00000000-0000-0000-0000-0000000000f1', origin: 'host', id: '00000000-0000-0000-0000-0000000000f1',
  source: 'ad', sources: ['ad', 'neighbor'], hostname: 'srv-01', fqdn: 'srv-01.example.com', ip: '10.0.0.21',
  mac: '02a7000000f1', os_name: 'Ubuntu 24.04', ou: 'OU=Servers,DC=example,DC=com', first_seen: '2026-12-01T08:00:00Z',
  last_seen: '2026-12-15T08:00:00Z', last_logon: null, stale: false, ignored: false, pxe_status: null,
  manufacturer: null, model: null, details: {}, push: job };
const pxeRow = { ...row, key: 'pxe:00000000-0000-0000-0000-0000000000f3', origin: 'pxe', id: '00000000-0000-0000-0000-0000000000f3',
  source: 'pxe', sources: ['pxe'], hostname: null, fqdn: null, ip: '10.0.0.30', mac: '02a7000000f3', os_name: null, ou: null,
  pxe_status: 'discovered', manufacturer: 'Example Corp', model: 'X1', push: null };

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
    '/client-push/jobs': { jobs: [job] },
  });
  await page.goto('/settings/discovery');
  for (const list of ['discovery-ad-accounts', 'discovery-ssh-accounts', 'discovery-certificates', 'discovery-sources',
    'discovery-groups', 'discovery-probes', 'settings-push-jobs']) {
    await expect(page.getByTestId(`${list}-loading`)).toHaveText('Loading...');
  }
  await expect(page.getByLabel('Allow subnet probes')).toBeDisabled();
  release();
  await expect(page.getByTestId(`discovery-account-${account.id}`)).toBeVisible();
  await expect(page.getByTestId(`discovery-source-${source.id}`)).toBeVisible();
  await expect(page.getByLabel(group.name)).toBeChecked();
  await expect(page.getByRole('cell', { name: probe.cidr })).toBeVisible();
  await expect(page.getByTestId(`push-job-${job.id}`)).toBeVisible();
  expect(await emptySeen(page)).toEqual([]);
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
  await page.goto('/discovered');
  const line = page.getByTestId(`discovered-row-${free.key}`);
  await line.getByRole('button', { name: 'Ignore' }).click();
  await expect.poll(() => calls[0]).toBe(`PATCH /api/v1/discovered/host/${free.id}/ignore {"ignored":true}`);
  await line.getByRole('button', { name: 'Install agent' }).click();
  await line.getByLabel('Install with account').selectOption({ label: 'Second' });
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
