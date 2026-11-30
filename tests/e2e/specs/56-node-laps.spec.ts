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
