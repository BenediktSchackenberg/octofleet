import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The Events page: one list of security events, the Windows event log and file audit, filters in
// the URL, keyset paging (Older / Newer), and the old pages redirect with their filter.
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
  await expect(rows.first().getByTestId('events-source')).toHaveText('Security');
  await expect(page).toHaveURL(/q=wmiapsrv/);
  // its details are label-value rows grouped by topic, not JSON
  await rows.first().click();
  await expect(page.getByTestId('events-details')).toContainText('WmiApSrv.exe');
  await expect(page.getByTestId('events-details')).not.toContainText('{"');
  await rows.first().click();

  // source and severity filters, kept in the URL and read back after a reload
  await page.getByTestId('events-search').fill('');
  await page.getByTestId('events-search').press('Enter');
  await page.getByTestId('events-source-eventlog').click();
  await expect(rows).toHaveCount(1);
  await expect(page).toHaveURL(/source=eventlog/);
  await page.getByTestId('events-severity-medium').click();
  await expect(page).toHaveURL(/severity=medium/);
  await expect(rows).toHaveCount(0);
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('events-severity-medium')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByTestId('events-source-eventlog')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByTestId('events-node')).toHaveValue(host);

  // a row opens its details
  await page.goto(`/events?node=${host}&source=eventlog`, { waitUntil: 'domcontentloaded' });
  await rows.first().click();
  await expect(page.getByText('The Spooler service terminated unexpectedly').last()).toBeVisible();

  // the old pages land on the Events page with their filter
  await page.goto('/eventlog', { waitUntil: 'domcontentloaded' });
  await expect(page).toHaveURL(/\/events\?source=eventlog$/);
  await page.goto('/security/events?tab=logon', { waitUntil: 'domcontentloaded' });
  await expect(page).toHaveURL(/\/events\?source=security&type=logon$/);
  await expect(page.getByTestId('events-type')).toHaveValue('logon');
  await page.goto('/security/file-audit', { waitUntil: 'domcontentloaded' });
  await expect(page).toHaveURL(/\/events\?source=file$/);
});
