import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The Updates tab's *Update client* section: where the Windows Update client searches, the policies under their
// Group Policy names with value meanings and origin, warnings first (pushed as the Windows agent reads them;
// names and addresses invented).
const MU = '7971f918-a847-4430-9279-4a52d1efe18d';
const WSUS = '3da21691-e39d-4da6-8a4b-b43877bcb1b7';
const services = (start: string) => ['wuauserv', 'UsoSvc', 'BITS', 'DoSvc'].map((name) => ({ name, installed: true, state: 'Running', startType: start }));

async function push(request: import('@playwright/test').APIRequestContext, name: string, osName: string, updateClient?: object) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const security: Record<string, unknown> = { firewall: { profiles: [{ name: 'Domain', enabled: true }] } };
  if (updateClient) security.updateClient = updateClient;
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: name, nodeId: name, security, system: { os: { name: osName } },
  } })).ok()).toBeTruthy();
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('locale', 'en');
    // catch what is copied: the clipboard API and the plain-HTTP fallback
    const w = window as unknown as { __copied?: string };
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async (text: string) => { w.__copied = text; } } });
    document.execCommand = ((cmd: string) => {
      if (cmd === 'copy') w.__copied = (document.querySelector('textarea[readonly]') as HTMLTextAreaElement | null)?.value;
      return true;
    }) as typeof document.execCommand;
  });
});

test('Update client: automatic updates off by policy is the first thing on a workstation', async ({ page, request }) => {
  const name = `e2e-wucfg-ws-${Date.now()}`;
  await push(request, name, 'Microsoft Windows 10 Pro', {
    policies: [
      { key: 'AU', name: 'NoAutoUpdate', value: 1, origin: 'localGpo' },
      { key: 'WindowsUpdate', name: 'DisableWindowsUpdateAccess', value: 1, origin: 'localGpo' },
      // Windows Update's own values (agent 0.9.53): one with a policy's name, never read as that policy
      { key: 'WuaPolicyState', name: 'NoAutoUpdate', value: 0, origin: 'wua' },
      { key: 'WuaAutoUpdate', name: 'AUOptions', value: 1, origin: 'wua' },
      { key: 'WuaPolicyState', name: 'IsWUfBConfigured', value: 0, origin: 'wua' },
      // the Settings app: a pause is named and warned about, its bookkeeping is no row
      { key: 'UX', name: 'PauseUpdatesExpiryTime', value: '2099-01-15T10:00:00Z', origin: 'local' },
      { key: 'UX', name: 'LastToastAction', value: 947, origin: 'local' },
    ],
    services: [{ name: 'Microsoft Update', serviceId: MU, isDefaultAUService: true, isManaged: false, isRegisteredWithAU: true, serviceUrl: '' }],
    autoUpdate: { serviceEnabled: true, notificationLevel: 1, lastSearchSuccess: null, lastInstallSuccess: null },
    windowsServices: services('Manual'), rebootPending: false, configMgrClient: false, wsusServer: false,
    groupPolicyObjects: [], groupPolicyCacheRead: false, osBuild: 26100, osDisplayVersion: '24H2', osEdition: 'Professional', errors: [],
  });
  await page.goto(`/nodes/${name}?tab=updates&updates=client`, { waitUntil: 'domcontentloaded' });
  const section = page.getByTestId('node-update-client');
  const warnings = page.getByTestId('update-client-warnings');
  await expect(warnings.locator('li').first()).toContainText('Automatic updates are turned off by policy (Local Group Policy)');
  // the policy turns Windows Update off for users and Windows itself, not for Octofleet's installations
  await expect(warnings).toContainText('Windows Update is turned off for users and for Windows itself by policy (Local Group Policy): updates come only through Octofleet');
  await expect(section.locator('[data-setting="disableWindowsUpdateAccess"]')).toContainText('Octofleet searches and installs only through a WSUS server, never online');
  // "last search": Octofleet's own above, any search in the section - two labels, not one fact twice
  await expect(section).toContainText('Last successful search (Windows, Octofleet or another tool)');
  // its own view of the Updates tab
  await expect(page.getByRole('tab', { name: 'Update client' })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByTestId('update-client-source')).toContainText('Microsoft Update');
  // the warnings come before the facts and the policies
  const warnBox = await warnings.boundingBox();
  const policyBox = await page.getByTestId('update-client-policies').boundingBox();
  expect(warnBox!.y).toBeLessThan(policyBox!.y);
  await expect(section.locator('[data-setting="noAutoUpdate"]')).toContainText('Off - automatic updates disabled · Local Group Policy');
  await expect(section).toContainText('Windows 11 24H2 (26100)');
  // one answer for the switch: the effective state with its origin, never "Enabled" (ServiceEnabled) next to the warning
  await expect(section.getByTestId('update-client-automatic-updating')).toHaveText('Off - by Local Group Policy');
  await expect(section.getByTestId('update-client-automatic-updating')).toHaveAttribute('title', 'Notification level: Disabled');
  const stateGroup = section.locator('dl', { has: page.getByTestId('update-client-automatic-updating') });
  await expect(stateGroup).not.toContainText('Enabled');
  await expect(stateGroup.locator('div', { hasText: 'Windows Update components' })).toContainText('Available');
  // the raw registry name is in the label's hover text
  await expect(section.locator('dt[title*="NoAutoUpdate"]')).toHaveCount(1);
  // every policy group in its place on every node; an empty one says so (a missing one moved the rest)
  const policies = page.getByTestId('update-client-policies');
  await expect(policies.locator('h3')).toHaveText(['Policies', 'Search and source', 'Automatic updates', 'Deferrals and versions',
    'Restarts', 'User access', 'Delivery Optimization']);
  await expect(policies).toContainText('Nothing set - Windows default');
  // Windows Update's own values are never a policy row; Windows Update for Business as Windows applies it
  await expect(section.locator('[data-setting="noAutoUpdate"]')).toHaveCount(1);
  await expect(page.getByTestId('update-client-wufb-applied')).toHaveText('Not configured');
  // the Settings app: the pause in words with a warning; its bookkeeping and no raw lists on the page
  await expect(warnings.locator('[data-warning="updatesPaused"]')).toContainText('Updates are paused in the Settings app until');
  await expect(section.locator('[data-setting="uxPauseUpdatesUntil"]')).toContainText('until');
  await expect(section).not.toContainText('LastToastAction');
  await expect(section.locator('details')).toHaveCount(0);
  // every raw value, for a ticket: registry path = value (origin)
  await section.getByTestId('update-client-copy-raw').click();
  await expect(section.getByTestId('update-client-copy-raw')).toContainText('Copied (7)');
  const copied = await page.evaluate(() => (window as unknown as { __copied?: string }).__copied ?? '');
  const lines = copied.trimEnd().split('\n');
  expect(lines).toHaveLength(7);
  expect(lines).toContain('HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\WindowsUpdate\\Auto Update\\AUOptions = 1 (wua)');
  expect(lines).toContain('HKLM\\SOFTWARE\\Microsoft\\WindowsUpdate\\UX\\Settings\\LastToastAction = 947 (local)');
});

test('Update client: a WSUS server by domain Group Policy, settings in words', async ({ page, request }) => {
  const name = `e2e-wucfg-srv-${Date.now()}`;
  await push(request, name, 'Microsoft Windows Server 2022 Standard', {
    policies: [
      { key: 'WindowsUpdate', name: 'WUServer', value: 'https://updates.example.test:8531', origin: 'gpo' },
      { key: 'WindowsUpdate', name: 'WUStatusServer', value: 'https://updates.example.test:8531', origin: 'gpo' },
      { key: 'WindowsUpdate', name: 'TargetGroupEnabled', value: 1, origin: 'gpo' },
      { key: 'WindowsUpdate', name: 'TargetGroup', value: 'server', origin: 'gpo' },
      { key: 'AU', name: 'UseWUServer', value: 1, origin: 'gpo' },
      { key: 'AU', name: 'AUOptions', value: 7, origin: 'gpo' },
      { key: 'AU', name: 'ScheduledInstallTime', value: 3, origin: 'gpo' },
      { key: 'AU', name: 'DetectionFrequency', value: 6, origin: 'gpo' },
      { key: 'DeliveryOptimization', name: 'DODownloadMode', value: 1, origin: 'gpo' },
    ],
    services: [
      { name: 'Windows Server Update Service', serviceId: WSUS, isDefaultAUService: true, isManaged: true, isRegisteredWithAU: true, serviceUrl: '' },
      { name: 'Microsoft Update', serviceId: MU, isDefaultAUService: false, isManaged: false, isRegisteredWithAU: true, serviceUrl: '' },
    ],
    autoUpdate: { serviceEnabled: true, notificationLevel: 4, lastSearchSuccess: '2026-12-01T03:00:00Z', lastInstallSuccess: null },
    windowsServices: services('Automatic'), rebootPending: true, configMgrClient: false, wsusServer: true,
    groupPolicyObjects: ['Server updates'], groupPolicyCacheRead: true, osBuild: 20348, osEdition: 'ServerStandard', errors: [],
  });
  await page.goto(`/nodes/${name}?tab=updates&updates=client`, { waitUntil: 'domcontentloaded' });
  const section = page.getByTestId('node-update-client');
  await expect(page.getByTestId('update-client-source')).toHaveText('WSUS https://updates.example.test:8531 - no internet fallback');
  await expect(page.getByTestId('update-client-warnings')).toHaveCount(0);
  await expect(section).toContainText('Windows Server Update Service (default, managed)');
  await expect(section.locator('[data-setting="auOptions"]')).toContainText('7 - Auto download, notify to install, notify to restart · Group Policy (domain) · legacy on Windows 11');
  await expect(section.locator('[data-setting="scheduledInstallTime"]')).toContainText('03:00');
  await expect(section.locator('[data-setting="detectionFrequency"]')).toContainText('6 hours');
  await expect(section.locator('[data-setting="doDownloadMode"]')).toContainText('LAN (peers on the same network)');
  await expect(section.getByTestId('update-client-automatic-updating')).toHaveText(
    'On - download automatically, notify before installation and restart - by Group Policy (domain)');
  await expect(section).toContainText('This node is a WSUS server');
  await expect(section).toContainText('Server updates');
  await expect(section).toContainText('Windows Server 2022');
});

test('Update client: an older agent says which agent it needs', async ({ page, request }) => {
  const name = `e2e-wucfg-old-${Date.now()}`;
  await push(request, name, 'Microsoft Windows Server 2019 Standard');
  await page.goto(`/nodes/${name}?tab=updates&updates=client`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('node-update-client')).toContainText('Needs agent 0.9.50');
});

test('Update client: source per update class one per line; Windows\' "dual scan" flag is not called dual scan then', async ({ page, request }) => {
  const name = `e2e-wucfg-class-${Date.now()}`;
  await push(request, name, 'Microsoft Windows 11 Pro', {
    policies: [
      { key: 'WindowsUpdate', name: 'WUServer', value: 'http://updates.example.test:8530', origin: 'gpo' },
      { key: 'WindowsUpdate', name: 'WUStatusServer', value: 'http://updates.example.test:8530', origin: 'gpo' },
      { key: 'AU', name: 'UseWUServer', value: 1, origin: 'gpo' },
      { key: 'AU', name: 'UseUpdateClassPolicySource', value: 1, origin: 'gpo' },
      { key: 'WindowsUpdate', name: 'SetPolicyDrivenUpdateSourceForOtherUpdates', value: 0, origin: 'gpo' },
      { key: 'WindowsUpdate', name: 'SetPolicyDrivenUpdateSourceForDriverUpdates', value: 0, origin: 'gpo' },
      { key: 'WindowsUpdate', name: 'SetPolicyDrivenUpdateSourceForQualityUpdates', value: 1, origin: 'gpo' },
      { key: 'WindowsUpdate', name: 'SetPolicyDrivenUpdateSourceForFeatureUpdates', value: 1, origin: 'gpo' },
      // Windows sets this when the classes' sources are mixed
      { key: 'WuaPolicyState', name: 'IsWUfBConfigured', value: 1, origin: 'wua' },
      { key: 'WuaPolicyState', name: 'IsWUfBDualScanActive', value: 1, origin: 'wua' },
    ],
    services: [{ name: 'Windows Server Update Service', serviceId: WSUS, isDefaultAUService: true, isManaged: true, isRegisteredWithAU: true, serviceUrl: '' }],
    autoUpdate: { serviceEnabled: true, notificationLevel: 4, lastSearchSuccess: null, lastInstallSuccess: null },
    windowsServices: services('Manual'), rebootPending: false, configMgrClient: false, wsusServer: false,
    groupPolicyObjects: [], groupPolicyCacheRead: false, osBuild: 26100, osDisplayVersion: '24H2', osEdition: 'Professional', errors: [],
  });
  await page.goto(`/nodes/${name}?tab=updates&updates=client`, { waitUntil: 'domcontentloaded' });
  const table = page.getByTestId('update-client-class-sources');
  // one class per line, in the Group Policy's order, each with its source
  await expect(table.locator('dt')).toHaveText(['Feature updates', 'Quality updates', 'Drivers', 'Other updates']);
  await expect(table.locator('dd')).toHaveText(['WSUS', 'WSUS', 'Windows Update', 'Windows Update']);
  await expect(page.getByTestId('node-update-client')).not.toContainText(' · Feature updates');
  // the two sources look different
  const wsusColor = await table.locator('dd').first().evaluate((e) => getComputedStyle(e).color);
  const wuColor = await table.locator('dd').last().evaluate((e) => getComputedStyle(e).color);
  expect(wsusColor).not.toBe(wuColor);
  // configured on purpose: no "dual scan" warning or label
  await expect(page.getByTestId('update-client-wufb-applied')).toHaveText('Configured · searches WSUS and Windows Update (source per update class)');
  await expect(page.getByTestId('node-update-client')).not.toContainText(/dual scan/i);
});
