import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// How the Windows agent was installed: the node page names it (MSI or install script, and what deploys it),
// and the Remove dialog warns about a deployment that would install the agent again.
test('node page: installed by MSI via Group Policy, the Remove dialog warns', async ({ page, request }) => {
  const host = `E2E-INST-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: host, nodeId: host,
    system: { os: { name: 'Microsoft Windows 11 Pro', agentVersion: '0.9.54' }, agentInstallation: {
      method: 'msi', productCode: '{ACE97BAD-499A-4AEC-9057-CCAC812CE31E}', msiVersion: '0.9.4',
      deployedBy: [
        { kind: 'gpoSoftwareInstallation', name: 'Octofleet Agent', gpo: 'Agents - workstations', comesBack: true },
        { kind: 'gppScheduledTask', name: 'Install agent once', gpo: '{AAA}', applyOnce: true, comesBack: false },
      ],
      evidence: ['Windows Installer has the agent MSI'], errors: [] } },
  } })).ok()).toBeTruthy();
  const nodeUuid = (await (await request.get(`${API_URL}/api/v1/nodes/${host}`, { headers })).json()).id;

  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${nodeUuid}`, { waitUntil: 'domcontentloaded' });
  const row = page.getByTestId('agent-installed-by');
  await expect(row).toContainText('MSI 0.9.4');
  await expect(row).toContainText('Group Policy software installation "Octofleet Agent" in GPO Agents - workstations');
  await expect(row).toContainText('Group Policy Preferences scheduled task "Install agent once" in GPO {AAA} (applied once)');

  await page.getByRole('button', { name: 'More actions' }).click();
  await page.getByRole('menuitem', { name: /Remove node/ }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByTestId('removal-installed-by')).toContainText('Installed by: MSI 0.9.4');
  const warning = dialog.getByTestId('removal-reinstall-warning');
  await expect(warning).toContainText('Windows installs the agent again after the removal');
  // only the deployment that comes back - the task applied once does not
  await expect(warning.locator('li')).toHaveCount(1);
  await expect(warning).toContainText('Agents - workstations');
});

test('node page: an agent installed by the install script, no warning', async ({ page, request }) => {
  const host = `E2E-INST-S-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: host, nodeId: host,
    system: { os: { name: 'Microsoft Windows Server 2025 Standard', agentVersion: '0.9.54' },
      agentInstallation: { method: 'script', deployedBy: [], evidence: [], errors: [] } },
  } })).ok()).toBeTruthy();
  const nodeUuid = (await (await request.get(`${API_URL}/api/v1/nodes/${host}`, { headers })).json()).id;
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${nodeUuid}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('agent-installed-by')).toHaveText('Install script');
  await page.getByRole('button', { name: 'More actions' }).click();
  await page.getByRole('menuitem', { name: /Remove node/ }).click();
  await expect(page.getByRole('dialog').getByTestId('removal-installed-by')).toContainText('Installed by: Install script');
  await expect(page.getByRole('dialog').getByTestId('removal-reinstall-warning')).toHaveCount(0);
});
