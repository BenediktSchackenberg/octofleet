import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The Events page: one list of security events, the Windows event log and file audit, filters in
// the URL, keyset paging (Older / Newer), and the old pages redirect with their filter.
// The Windows Security log type says it holds failure audits and security changes, and where logons and processes are
test('events page: the Security log type says what it holds', async ({ page }) => {
  await page.goto('/events', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/events?type=eventlog.security&node=E2E-NO-SUCH-NODE-${Date.now()}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('events-security-log-hint')).toContainText('failure audits');
  await expect(page.getByTestId('events-security-log-hint')).toContainText('security changes');
  await expect(page.getByTestId('events-security-log-hint')).toContainText('Security sensors');
});

// A process start taken from Security event 4688 shows that event ID, a process the agent started says so,
// and the quick filter "Security changes" finds an account created (4720) from the Security log
test('events page: 4688 as event ID, processes of the agent, Security changes', async ({ page, request }) => {
  const host = `E2E-SEC-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/system`, {
    headers, data: { hostname: host, nodeId: host, os: { name: 'Microsoft Windows Server 2025 Standard' } },
  })).ok()).toBeTruthy();
  const now = Date.now();
  const events = [
    { event_type: 'process.create', node_id: host, timestamp: new Date(now - 3 * 60_000).toISOString(), user: { username: 'SYSTEM' },
      process: { name: 'powershell.exe', command_line: 'powershell.exe -NoProfile -Command Get-MpComputerStatus' },
      metadata: { event_id: 4688, log: 'Security', started_by: 'Octofleet agent' } },
    { event_type: 'process.create', node_id: host, timestamp: new Date(now - 2 * 60_000).toISOString(), user: { username: 'admin' },
      process: { name: 'notepad.exe' }, metadata: { event_id: 4688, log: 'Security' } },
  ];
  expect((await request.post(`${API_URL}/api/v1/ingest/events/normalized`, { headers, data: { events } })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/nodes/${host}/eventlog`, {
    headers, data: { events: [{ logName: 'Security', eventId: 4720, level: 4, levelName: 'SuccessAudit', source: 'Microsoft-Windows-Security-Auditing',
      message: 'A user account was created.', timestamp: new Date(now - 60_000).toISOString() }] },
  })).ok()).toBeTruthy();

  await page.goto('/events', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/events?node=${host}`, { waitUntil: 'domcontentloaded' });
  const rows = page.getByTestId('events-row');
  await expect(rows).toHaveCount(3);
  const notepad = rows.filter({ hasText: 'notepad.exe' });
  const agent = rows.filter({ hasText: 'Get-MpComputerStatus' });
  await expect(notepad.getByTestId('events-event-id-cell')).toHaveText('4688');
  await expect(agent.getByTestId('events-event-id-cell')).toHaveText('4688');
  await expect(agent.getByTestId('events-by-agent')).toHaveText('Octofleet agent');
  await expect(notepad.getByTestId('events-by-agent')).toHaveCount(0);
  await agent.getByTestId('events-source').click();
  await expect(page.getByTestId('events-details')).toContainText('Octofleet agent');

  // "Hide Octofleet agent processes" (in the Filters panel): the agent's PowerShell leaves the list, in the URL,
  // off by default
  await page.getByTestId('events-filters-toggle').click();
  await expect(page.getByTestId('events-hide-agent')).not.toBeChecked();
  await page.getByTestId('events-hide-agent').check();
  await expect(rows).toHaveCount(2);
  await expect(rows.filter({ hasText: 'Get-MpComputerStatus' })).toHaveCount(0);
  await expect(page).toHaveURL(/hide_agent=1/);
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(rows).toHaveCount(2);
  await expect(page.getByTestId('events-active-filter')).toHaveText(['Hide Octofleet agent processes']);
  await page.getByTestId('events-filters-toggle').click();
  await expect(page.getByTestId('events-hide-agent')).toBeChecked();
  await expect(rows).toHaveCount(2);
  await page.getByTestId('events-hide-agent').uncheck();
  await expect(rows).toHaveCount(3);

  // the quick filter: only the Security log change
  await page.goto(`/events?node=${host}&event_id=1102,4719,4720,4722,4723,4724,4725,4726,4728,4729,4732,4733,4756,4757,4740,4697,4698`, { waitUntil: 'domcontentloaded' });
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText('A user account was created');
  await expect(page.getByTestId('events-active-filter')).toHaveText(['Security changes']);
});

test('events page: search, filters in the URL, paging, old pages redirect', async ({ page, request }) => {
  const host = `E2E-EV-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/system`, {
    headers, data: { hostname: host, nodeId: host, os: { name: 'Microsoft Windows Server 2025 Standard' } },
  })).ok()).toBeTruthy();
  const now = Date.now();
  // 60 process events (one more page than 50) and one event log error
  const events = Array.from({ length: 60 }, (_, i) => ({
    event_type: 'process.create', node_id: host, timestamp: new Date(now - (i + 2) * 60_000).toISOString(),
    user: { username: `${host}$` }, process: { name: i === 0 ? 'WmiApSrv.exe' : `tool${i}.exe` },
  }));
  expect((await request.post(`${API_URL}/api/v1/ingest/events/normalized`, { headers, data: { events } })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/nodes/${host}/eventlog`, {
    headers, data: { events: [{ logName: 'System', eventId: 7031, level: 1, levelName: 'Error', source: 'Service Control Manager',
      message: 'The Spooler service terminated unexpectedly', timestamp: new Date(now - 60_000).toISOString() }] },
  })).ok()).toBeTruthy();

  await page.goto('/events', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/events?node=${host}`, { waitUntil: 'domcontentloaded' });
  const rows = page.getByTestId('events-row');
  await expect(page.getByTestId('events-table').locator('thead')).toContainText('Source');

  // newest first: the event log error, then the processes; 50 per page
  await expect(rows).toHaveCount(50);
  await expect(rows.first().getByTestId('events-source')).toHaveText('System log');
  await expect(rows.first()).toContainText('Service Control Manager');
  await expect(rows.first()).toContainText('High');
  await page.getByTestId('events-older').click();
  await expect(rows).toHaveCount(11);
  await expect(page.getByText('Page 2')).toBeVisible();
  await expect(page.getByTestId('events-older')).toBeDisabled();
  await page.getByTestId('events-newer').click();
  await expect(rows).toHaveCount(50);

  // full-text search after typing 3 characters; the filter goes into the URL
  await page.getByTestId('events-search').fill('wmiapsrv');
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText('Process started');
  await expect(rows.first().getByTestId('events-source')).toHaveText('Security sensors');
  await expect(page).toHaveURL(/q=wmiapsrv/);
  // the x clears the search text and the search
  await page.getByTestId('events-search-clear').click();
  await expect(page.getByTestId('events-search')).toHaveValue('');
  await expect(page).not.toHaveURL(/q=/);
  await expect(rows).toHaveCount(50);
  await page.getByTestId('events-search').fill('wmiapsrv');
  await expect(rows).toHaveCount(1);
  // its details are label-value rows grouped by topic, not JSON
  await rows.first().locator('td').first().click();
  await expect(page.getByTestId('events-details')).toContainText('WmiApSrv.exe');
  await expect(page.getByTestId('events-details')).not.toContainText('{"');
  await rows.first().locator('td').first().click();

  // source and severity filters, kept in the URL and read back after a reload
  await page.getByTestId('events-search').fill('');
  await page.getByTestId('events-search').press('Enter');
  // the filters sit behind the Filter button; active ones show as removable chips
  await expect(page.getByTestId('events-filters')).toHaveCount(0);
  await page.getByTestId('events-filters-toggle').click();
  await page.getByTestId('events-source-eventlog').click();
  await expect(rows).toHaveCount(1);
  await expect(page).toHaveURL(/source=eventlog/);
  await page.getByTestId('events-severity-medium').click();
  await expect(page).toHaveURL(/severity=medium/);
  await expect(rows).toHaveCount(0);
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('events-active-filter')).toHaveText(['Windows event log', 'Medium']);
  await page.getByTestId('events-filters-toggle').click();
  await expect(page.getByTestId('events-severity-medium')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByTestId('events-source-eventlog')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByTestId('events-node')).toHaveValue(host);

  // a row opens its details
  await page.goto(`/events?node=${host}&source=eventlog`, { waitUntil: 'domcontentloaded' });
  await rows.first().locator('td').first().click();
  await expect(page.getByText('The Spooler service terminated unexpectedly').last()).toBeVisible();
  // the quick filters set their event IDs: reboots and shutdowns (1074 says who restarted)
  await page.goto(`/events?node=${host}`, { waitUntil: 'domcontentloaded' });
  await page.getByTestId('events-filters-toggle').click();
  await page.getByTestId('events-reboots').click();
  await expect(page).toHaveURL(/event_id=1074%2C1076%2C6005%2C6006%2C6008%2C41/);
  await expect(page.getByTestId('events-active-filter')).toHaveText(['Reboots and shutdowns']);
  await expect(rows).toHaveCount(0);
  await page.getByTestId('events-crashes').click();
  await expect(page.getByTestId('events-active-filter')).toHaveText(['Crashes']);
  await expect(rows).toHaveCount(1);   // 7031: the Spooler service terminated unexpectedly
  await page.goto(`/events?node=${host}&source=eventlog`, { waitUntil: 'domcontentloaded' });
  await rows.first().locator('td').first().click();
  // the event ID is a column of its own and a filter
  await expect(rows.first().getByTestId('events-event-id-cell')).toHaveText('7031');
  await page.goto(`/events?node=${host}&event_id=7031`, { waitUntil: 'domcontentloaded' });
  await expect(rows).toHaveCount(1);
  await expect(page.getByTestId('events-event-id')).toHaveValue('7031');
  await page.goto(`/events?node=${host}&event_id=1000`, { waitUntil: 'domcontentloaded' });
  await expect(rows).toHaveCount(0);
  await page.goto(`/events?node=${host}&source=eventlog`, { waitUntil: 'domcontentloaded' });
  await rows.first().locator('td').first().click();
  // events around this one: the node's events 10 minutes before and after, all sources
  await page.getByTestId('events-around').click();
  await expect(page).toHaveURL(/range=custom/);
  await expect(page).not.toHaveURL(/source=/);
  await expect(page.getByTestId('events-node')).toHaveValue(host);
  await expect(rows.filter({ hasText: 'Process started' }).first()).toBeVisible();
  await rows.first().locator('td').first().click();
  // copy one event as text (the fallback copy works on plain HTTP too)
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write']).catch(() => undefined);
  await page.getByTestId('events-copy').click();
  await expect(page.getByTestId('events-copy')).toContainText('Copied');
  // export the current view as CSV
  const download = page.waitForEvent('download');
  await page.getByTestId('events-export-csv').click();
  expect((await download).suggestedFilename()).toMatch(/^events-\d{8}-\d{4}\.csv$/);

  // the old pages land on the Events page with their filter
  await page.goto('/eventlog', { waitUntil: 'domcontentloaded' });
  await expect(page).toHaveURL(/\/events\?source=eventlog$/);
  await page.goto('/security/events?tab=logon', { waitUntil: 'domcontentloaded' });
  await expect(page).toHaveURL(/\/events\?source=security&type=logon$/);
  await page.getByTestId('events-filters-toggle').click();
  await expect(page.getByTestId('events-type')).toHaveValue('logon');
  await page.goto('/security/file-audit', { waitUntil: 'domcontentloaded' });
  await expect(page).toHaveURL(/\/events\?source=file$/);
});
