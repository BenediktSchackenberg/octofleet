import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The Events page's Recurring view: the events of a range grouped by source, provider and event
// ID with events, nodes and top nodes; sortable; a group opens the list with its events.
test('events recurring view: groups, sort, open the list, switch views', async ({ page, request }) => {
  const stamp = Date.now();
  const provider = `E2E-Recurring-${stamp}`;
  const hosts = [`E2E-REC-A-${stamp}`, `E2E-REC-B-${stamp}`];
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const now = Date.now();
  for (const [i, host] of hosts.entries()) {
    expect((await request.post(`${API_URL}/api/v1/inventory/system`, {
      headers, data: { hostname: host, nodeId: host, os: { name: 'Microsoft Windows Server 2025 Standard' } },
    })).ok()).toBeTruthy();
    const events = Array.from({ length: i === 0 ? 3 : 1 }, (_, n) => ({
      logName: 'System', eventId: 7031, level: 1, levelName: 'Error', source: provider,
      message: `The Spooler service terminated unexpectedly (${n})`, timestamp: new Date(now - (n + 1) * 60_000).toISOString(),
    }));
    expect((await request.post(`${API_URL}/api/v1/nodes/${host}/eventlog`, { headers, data: { events } })).ok()).toBeTruthy();
  }

  await page.goto('/events', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/events?view=recurring&source=eventlog&range=1h', { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('events-view-recurring')).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByTestId('recurring-table').locator('thead')).toContainText('Top nodes');
  const row = page.getByTestId('recurring-row').filter({ hasText: provider });
  await expect(row).toHaveCount(1);
  await expect(row.getByTestId('recurring-source')).toContainText('System log');
  await expect(row.getByTestId('recurring-source')).toContainText('High');
  await expect(row.getByTestId('recurring-nodes')).toHaveText('2');
  await expect(row.getByTestId('recurring-events')).toHaveText('4');
  await expect(row.getByTestId('recurring-top-nodes')).toContainText(`${hosts[0]}3`);
  await expect(row).toContainText('The Spooler service terminated unexpectedly');
  await expect(page.getByTestId('recurring-summary')).toContainText('groups');

  // sort by events: the header shows it, the URL keeps it, a reload reads it back
  await page.getByTestId('recurring-sort-events').click();
  await expect(page).toHaveURL(/sort=events/);
  await expect(page.getByTestId('recurring-sort-events').locator('..')).toHaveAttribute('aria-sort', 'descending');
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('recurring-sort-events').locator('..')).toHaveAttribute('aria-sort', 'descending');
  await expect(page.getByTestId('recurring-source-eventlog')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByTestId('recurring-range')).toHaveValue('1h');

  // a group opens the list with its events: log, event ID and provider, over the counted range
  await page.getByTestId('recurring-row').filter({ hasText: provider }).getByTestId('recurring-open').click();
  await expect(page).toHaveURL(/type=eventlog\.system/);
  await expect(page).toHaveURL(/event_id=7031/);
  await expect(page).toHaveURL(/range=custom/);
  await expect(page).not.toHaveURL(/view=recurring/);
  await expect(page.getByTestId('events-view-list')).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByTestId('events-row')).toHaveCount(4);
  await expect(page.getByTestId('events-row').first()).toContainText(provider);

  // Back returns to the groups
  await page.goBack();
  await expect(page.getByTestId('events-view-recurring')).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByTestId('recurring-row').filter({ hasText: provider })).toHaveCount(1);

  // switching views keeps the range and the source
  await page.getByTestId('events-view-list').click();
  await expect(page).not.toHaveURL(/view=/);
  await expect(page).toHaveURL(/range=1h/);
  await expect(page.getByTestId('events-table')).toBeVisible();
  await page.getByTestId('events-view-recurring').click();
  await expect(page).toHaveURL(/view=recurring/);
  await expect(page.getByTestId('recurring-range')).toHaveValue('1h');
});
