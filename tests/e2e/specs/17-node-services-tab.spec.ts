import { test, expect, type Page, type APIRequestContext } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The node page's Services tab shows the services of both agents in one table:
// Windows (system inventory) and Linux (systemd units).

async function push(request: APIRequestContext, data: Record<string, unknown>) {
  const response = await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers: { ...(await getAuthHeaders()), 'Content-Type': 'application/json' },
    data,
  });
  expect(response.ok()).toBeTruthy();
}

async function openServicesTab(page: Page, hostname: string) {
  await page.goto(`/nodes/${hostname}`, { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  const tab = page.getByRole('tab', { name: /^Services$/ });
  await expect(tab).toBeVisible();
  await tab.click();
  return page.getByRole('tabpanel');
}

test('Services tab shows the services of a Windows node', async ({ page, request }) => {
  const hostname = `e2e-win-services-${Date.now()}`;
  await push(request, {
    hostname,
    nodeId: hostname,
    system: {
      os: { name: 'Microsoft Windows Server 2025 Standard', version: '10.0.26100' },
      services: {
        total: 2,
        running: 1,
        services: [
          { name: 'Spooler', displayName: 'Print Spooler', state: 'Running', startMode: 'Auto', startName: 'LocalSystem' },
          { name: 'Fax', displayName: 'Fax', state: 'Stopped', startMode: 'Manual', startName: 'NT AUTHORITY\\NetworkService' },
        ],
      },
    },
  });

  const panel = await openServicesTab(page, hostname);
  await expect(panel.getByText('Services (2)')).toBeVisible();
  await expect(panel.getByText('1 running · 1 stopped · 0 failed')).toBeVisible();
  await expect(panel.getByText('Print Spooler')).toBeVisible();
  await expect(panel.getByText('LocalSystem')).toBeVisible();

  await panel.getByPlaceholder('Search name, description or command line...').fill('spool');
  await expect(panel.getByText('Fax', { exact: true })).toHaveCount(0);
  await expect(panel.getByText('Spooler', { exact: true })).toBeVisible();
});

// The process a Windows service runs in: the svchost group (services of one group share one
// svchost.exe), else the program; the command line and description on expand; the view as CSV.
// Command lines come from the node: odd ones must not break the tab.
test('Services tab shows the host process, expands to the command line and exports the view', async ({ page, request }) => {
  const hostname = `e2e-win-svchost-${Date.now()}`;
  await push(request, {
    hostname,
    nodeId: hostname,
    system: {
      os: { name: 'Microsoft Windows Server 2025 Standard', version: '10.0.26100' },
      services: {
        total: 6,
        running: 4,
        services: [
          { name: 'Dnscache', displayName: 'DNS Client', state: 'Running', startMode: 'Auto', startName: 'NT AUTHORITY\\NetworkService',
            pathName: 'C:\\WINDOWS\\system32\\svchost.exe -k NetworkService -p', description: 'Caches DNS names.' },
          { name: 'Schedule', displayName: 'Task Scheduler', state: 'Running', startMode: 'Auto', startName: 'LocalSystem',
            pathName: 'C:\\WINDOWS\\system32\\svchost.exe -k netsvcs -p', description: 'Runs tasks.' },
          { name: 'MSSQLSERVER', displayName: 'SQL Server (MSSQLSERVER)', state: 'Running', startMode: 'Auto', startName: 'NT Service\\MSSQLSERVER',
            pathName: '"C:\\Program Files\\Microsoft SQL Server\\MSSQL16.MSSQLSERVER\\MSSQL\\Binn\\sqlservr.exe" -sMSSQLSERVER' },
          { name: 'Unquoted', displayName: 'Unquoted path', state: 'Stopped', startMode: 'Manual', startName: 'LocalSystem',
            pathName: 'C:\\Program Files\\Vendor Tool\\agent.exe --service', description: '=HYPERLINK("http://x")' },
          { name: 'Odd', displayName: 'Odd command line', state: 'Running', startMode: 'Manual', startName: 'LocalSystem', pathName: '"' },
          { name: 'NoPath', displayName: 'No command line', state: 'Stopped', startMode: 'Disabled', startName: 'LocalSystem' },
        ],
      },
    },
  });

  const panel = await openServicesTab(page, hostname);
  await expect(panel.getByText('Services (6)')).toBeVisible();
  await expect(panel.getByRole('columnheader', { name: 'Host process' })).toBeVisible();
  await expect(panel.getByRole('row').filter({ hasText: 'Dnscache' })).toContainText('svchost -k NetworkService');
  await expect(panel.getByRole('row').filter({ hasText: 'MSSQLSERVER' })).toContainText('sqlservr.exe');
  await expect(panel.getByRole('row').filter({ hasText: 'Unquoted path' })).toContainText('agent.exe');

  // one svchost group by its name
  const search = panel.getByPlaceholder('Search name, description or command line...');
  await search.fill('netsvcs');
  await expect(panel.getByText('Schedule', { exact: true })).toBeVisible();
  await expect(panel.getByText('Dnscache', { exact: true })).toHaveCount(0);
  // the x empties the search, and so does Esc
  await panel.getByTestId('services-search-clear').click();
  await expect(search).toHaveValue('');
  await expect(panel.getByText('Dnscache', { exact: true })).toBeVisible();
  await search.fill('netsvcs');
  await search.press('Escape');
  await expect(search).toHaveValue('');
  await expect(panel.getByTestId('services-search-clear')).toHaveCount(0);

  // expand: the full command line and the description
  await panel.getByRole('row').filter({ hasText: 'Dnscache' }).getByTestId('service-expand').click();
  const details = panel.getByTestId('service-details');
  await expect(details).toContainText('C:\\WINDOWS\\system32\\svchost.exe -k NetworkService -p');
  await expect(details).toContainText('Caches DNS names.');

  // the view as CSV: the filter applies, every field, formulas neutralised
  await panel.getByRole('combobox').selectOption('stopped');
  const [download] = await Promise.all([page.waitForEvent('download'), panel.getByTestId('services-export').click()]);
  expect(download.suggestedFilename()).toMatch(new RegExp(`^services-${hostname}-\\d{8}-\\d{4}\\.csv$`));
  const csv = (await import('fs')).readFileSync(await download.path() as string, 'utf8');
  const lines = csv.replace(/^\uFEFF/, '').trim().split('\r\n');
  expect(lines[0]).toBe('Name,Display name,State,State (reported),Start type,Account,Host,Command line,Description');
  expect(lines).toHaveLength(3);
  expect(csv).toContain('Unquoted,Unquoted path,stopped,Stopped,Manual,LocalSystem,agent.exe,C:\\Program Files\\Vendor Tool\\agent.exe --service,"\'=HYPERLINK(""http://x"")"');
  expect(csv).not.toContain('Dnscache');
});

test('Services tab shows the systemd units of a Linux node, failed ones first', async ({ page, request }) => {
  const hostname = `e2e-linux-services-${Date.now()}`;
  await push(request, {
    hostname,
    nodeId: hostname,
    services: {
      services: [
        { name: 'ssh', loadState: 'loaded', activeState: 'active', subState: 'running', description: 'OpenBSD Secure Shell server' },
        { name: 'cups', loadState: 'loaded', activeState: 'inactive', subState: 'dead', description: 'CUPS Scheduler' },
        { name: 'backup', loadState: 'loaded', activeState: 'failed', subState: 'failed', description: 'Nightly backup' },
      ],
      summary: { total: 3, active: 1, failed: 1, inactive: 1 },
      enabledServices: ['ssh', 'backup'],
    },
  });

  const panel = await openServicesTab(page, hostname);
  await expect(panel.getByText('Services (3)')).toBeVisible();
  await expect(panel.getByText('1 running · 1 stopped · 1 failed')).toBeVisible();
  const rows = panel.getByRole('row');
  await expect(rows.nth(1)).toContainText('backup');
  await expect(rows.nth(1)).toContainText('Failed');
  await expect(rows.nth(1)).toContainText('enabled');

  await panel.getByRole('combobox').selectOption('stopped');
  await expect(panel.getByText('cups', { exact: true })).toBeVisible();
  await expect(panel.getByText('ssh', { exact: true })).toHaveCount(0);
});

test('Services tab stays visible when no services were reported', async ({ page, request }) => {
  const hostname = `e2e-no-services-${Date.now()}`;
  await push(request, { hostname, nodeId: hostname, system: { os: { name: 'Ubuntu 26.04 LTS' } } });

  const panel = await openServicesTab(page, hostname);
  await expect(panel.getByText('The agent has not reported any services for this node yet.')).toBeVisible();
});

// Cards of the Linux agent stay on a Linux node when their data is missing, with a notice
test('a Linux node without load values or smartctl shows notices instead of hiding the cards', async ({ page, request }) => {
  const hostname = `e2e-linux-notices-${Date.now()}`;
  await push(request, {
    hostname,
    nodeId: hostname,
    services: { services: [], summary: { total: 0, active: 0, failed: 0, inactive: 0 }, enabledServices: [] },
    diskHealth: { smartctlAvailable: false, disks: [] },
  });

  await page.goto(`/nodes/${hostname}?tab=performance`, { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByText('The Linux agent has not reported load, memory and CPU values for this node.')).toBeVisible();

  // disk health is in the Hardware section of Overview
  await page.getByRole('tab', { name: /^Overview$/ }).click();
  await expect(page.getByText('smartctl is not installed – no SMART data (package smartmontools).')).toBeVisible();
});
