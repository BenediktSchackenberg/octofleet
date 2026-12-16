import { test, expect, type Route } from '@playwright/test';

// Settings -> Discovery, Settings -> Enrollment tokens and Without agent in the house style (docs/UI-STYLE.md):
// back link to Settings, sections with a heading, grey examples in the fields, empty states, and an account edit
// that keeps the stored password when the field stays empty. Every API answer is a fixture.

const user = { id: 'review-user', username: 'review', is_active: true, is_superuser: true, roles: ['admin'] };
const account = { id: '00000000-0000-0000-0000-0000000000a1', name: 'AD read account', kind: 'ad',
  username: 'svc-octofleet@example.com', scope: null };
const source = { id: '00000000-0000-0000-0000-0000000000b1', name: 'Example domain', host: 'dc01.example.com',
  base_dns: ['OU=Workstations,DC=example,DC=com'], enabled: true, running: false,
  last_run_at: '2026-12-15T08:00:00Z',
  last_error: 'dc01.example.com:636 closed the TLS handshake - the server has no certificate for LDAPS' };
const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, json: body });

let patched: Record<string, unknown> | null = null;

test.beforeEach(async ({ page }) => {
  patched = null;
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
    if (path.endsWith('/discovery/sources')) return json(route, { sources: [source] });
    if (path.endsWith('/discovery/neighbor-groups')) return json(route, { groupIds: [] });
    if (path.endsWith('/discovery/probes')) return json(route, { enabled: false, jobs: [] });
    if (path.endsWith('/client-push/settings')) return json(route, { enabled: false });
    if (path.endsWith('/client-push/jobs')) return json(route, { jobs: [] });
    if (path.endsWith('/enrollment-tokens')) return json(route, { tokens: [] });
    if (path.includes('/without-agent')) return json(route, { hosts: [], total: 0 });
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
  for (const section of ['Accounts', 'Active Directory sources', 'Passive neighbor discovery', 'Active subnet probe', 'Client push']) {
    await expect(page.getByRole('heading', { level: 2, name: section })).toBeVisible();
  }
  await expect(page.getByTestId('discovery-experimental')).toContainText('Experimental');
  await expect(page.getByLabel('Test against (host)')).toHaveAttribute('placeholder', 'dc01.example.com');
  await expect(page.getByLabel('Username')).toHaveAttribute('placeholder', 'svc-octofleet@example.com');
  await expect(page.getByLabel('Domain controller')).toHaveAttribute('placeholder', 'dc01.example.com');
  await expect(page.getByLabel('Base DNs')).toHaveAttribute('placeholder', /OU=Workstations,DC=example,DC=com/);
  await expect(page.getByLabel('Additional LDAP filter')).toHaveAttribute('placeholder', '(operatingSystem=Windows*)');
  await expect(page.getByLabel('Subnet', { exact: true })).toHaveAttribute('placeholder', '10.0.0.0/24');
  await expect(page.getByTestId('discovery-source-error')).toHaveText(/closed the TLS handshake/);
  await expect(page.getByRole('button', { name: 'Disable', exact: true })).toBeVisible();
  await expect(page.getByText('No groups yet.', { exact: false })).toBeVisible();
  await expect(page.getByText('No probes yet.')).toBeVisible();
});

test('discovery account edit keeps the password when the field stays empty', async ({ page }) => {
  await page.goto('/settings/discovery');
  await page.getByRole('button', { name: `Edit ${account.name}` }).click();
  await expect(page.getByText('Leave empty to keep the stored password.')).toBeVisible();
  await page.getByLabel('Name').first().fill('AD reader');
  await page.getByRole('button', { name: 'Save account' }).click();
  await expect.poll(() => patched).toEqual({ name: 'AD reader', username: account.username, scope: null });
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

test('without agent: sections, Windows push note, examples and empty state', async ({ page }) => {
  await page.goto('/without-agent');
  await expect(page.getByRole('heading', { level: 1, name: 'Without agent' })).toBeVisible();
  await expect(page.getByRole('heading', { level: 2, name: 'Discovered machines' })).toBeVisible();
  await expect(page.getByRole('heading', { level: 2, name: 'Client push jobs' })).toBeVisible();
  await expect(page.getByTestId('windows-push-off')).toContainText('NTLM');
  await expect(page.getByLabel('Install on (host)')).toHaveAttribute('placeholder', 'srv-01.example.com');
  await expect(page.getByTestId('without-agent-empty')).toBeVisible();
  await expect(page.getByText('No install jobs yet.')).toBeVisible();
});
