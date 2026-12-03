import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The Security tab says which LAPS manages the local administrator password and shows its policy
// (pushed as the Windows agent reads it from the registry) - with Windows LAPS' defaults marked.
test('node page: LAPS on the Security tab', async ({ page, request }) => {
  const name = `e2e-laps-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const laps = {
    state: 'windowsLapsAd', policySource: 'gpo', backupDirectory: 2, passwordAgeDays: null, passwordLength: 20,
    passwordComplexity: 4, administratorAccountName: 'LapsAdmin', adPasswordEncryptionEnabled: true,
    postAuthenticationActions: 3, postAuthenticationResetDelay: 8, legacyPolicy: true, legacyIgnored: true,
    legacyCseInstalled: false,
  };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: name, nodeId: name, security: { laps, firewall: { profiles: [{ name: 'Domain', enabled: true }] } },
    system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' } },
  } })).ok()).toBeTruthy();

  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${name}?tab=security`, { waitUntil: 'domcontentloaded' });
  const group = page.getByTestId('node-laps');
  await expect(group).toContainText('Windows LAPS (Active Directory)');
  await expect(group).toContainText('Group Policy');
  await expect(group).toContainText('LapsAdmin');
  await expect(group).toContainText('30 days (default)');
  await expect(group).toContainText('Letters, numbers and specials · 20 characters');
  await expect(group).toContainText('Reset the password and sign out, after 8 h');
  await expect(group).toContainText('Windows LAPS ignores it');
  await page.evaluate(() => localStorage.removeItem('locale'));
});

// LAPS that manages a disabled account (Windows logs event 10067): the password nobody can use is rotated,
// and the Security tab said "Windows LAPS (Active Directory)" in green. Agents from 0.9.56 report the account.
async function pushLaps(request: import('@playwright/test').APIRequestContext, name: string, laps: Record<string, unknown>) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: name, nodeId: name, security: { laps }, system: { os: { name: 'Microsoft Windows 11 Enterprise' } },
  } })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${name}`, { headers })).json();
  return node.id as string;
}

test('node page: LAPS warns when the managed account is disabled', async ({ page, request }) => {
  const id = await pushLaps(request, `e2e-laps-off-${Date.now()}`, {
    state: 'windowsLapsAd', policySource: 'gpo', backupDirectory: 2, administratorAccountName: null,
    managedAccountName: 'Administrator', managedAccountBuiltIn: true, managedAccountExists: true, managedAccountEnabled: false,
    lastIssueEventId: 10067, lastIssueEventTime: new Date(Date.now() - 3600_000).toISOString(),
  });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${id}?tab=security`, { waitUntil: 'domcontentloaded' });
  const group = page.getByTestId('node-laps');
  await expect(group.getByTestId('laps-account-problem')).toContainText('Managed account disabled');
  await expect(group).toContainText('Built-in administrator (Administrator)');
  await expect(group).toContainText('Event 10067');
  await expect(group).toContainText('the managed account is disabled');
  await expect(group).toContainText('LAPS rotates a password nobody can use');
});

test('node page: LAPS from an older agent shows nothing new; no policy says why', async ({ page, request }) => {
  const old = await pushLaps(request, `e2e-laps-old-${Date.now()}`, { state: 'windowsLapsAd', policySource: 'gpo', backupDirectory: 2 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${old}?tab=security`, { waitUntil: 'domcontentloaded' });
  const group = page.getByTestId('node-laps');
  await expect(group).toContainText('Windows LAPS (Active Directory)');
  await expect(group).toContainText('Built-in administrator');
  await expect(group).not.toContainText('Managed account');
  await expect(group).not.toContainText('Account state');
  await expect(group).not.toContainText('Last LAPS problem');

  const none = await pushLaps(request, `e2e-laps-none-${Date.now()}`, { state: 'notConfigured' });
  await page.goto(`/nodes/${none}?tab=security`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('node-laps')).toContainText('No LAPS policy reaches this device');
});
