import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Copying events for troubleshooting: the node page's Events tab is the Events page's search for
// that node (asked by its UUID - the agent ID is not the hostname here), and "Copy rows" puts the
// rows shown on the clipboard as tab-separated text with the details in full.
test('node events tab: search by UUID, copy one event and the rows shown', async ({ page, request }) => {
  const suffix = `${Date.now()}`;
  const agentId = `e2e-copy-agent-${suffix}`, host = `E2E-COPY-${suffix}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/system`, {
    headers, data: { hostname: host, nodeId: agentId, os: { name: 'Microsoft Windows 11 Pro' } },
  })).ok()).toBeTruthy();
  const nodeUuid = (await (await request.get(`${API_URL}/api/v1/nodes/${agentId}`, { headers })).json()).id;
  // a message with a tab, a line break and a leading "=" (a spreadsheet would run it as a formula)
  const message = '=1+1 Spooler\tstopped\nsecond line';
  expect((await request.post(`${API_URL}/api/v1/nodes/${agentId}/eventlog`, {
    headers, data: { events: [{ logName: 'System', eventId: 7031, level: 2, levelName: 'Error', source: 'Service Control Manager',
      message, timestamp: new Date(Date.now() - 60_000).toISOString(), recordId: 1 }] },
  })).ok()).toBeTruthy();

  // catch what is copied: both the clipboard API and the plain-HTTP fallback
  await page.addInitScript(() => {
    const w = window as unknown as { __copied?: string };
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async (text: string) => { w.__copied = text; } } });
    document.execCommand = ((cmd: string) => {
      if (cmd === 'copy') w.__copied = (document.querySelector('textarea[readonly]') as HTMLTextAreaElement | null)?.value;
      return true;
    }) as typeof document.execCommand;
  });
  await page.goto('/events', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${nodeUuid}?tab=events`, { waitUntil: 'domcontentloaded' });

  const panel = page.getByRole('tabpanel');
  const rows = panel.getByTestId('events-row');
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText('Service Control Manager');
  await expect(panel.getByRole('heading', { name: 'Security events, event log and file audit' })).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Events', exact: true })).toBeVisible();
  // a node page shows no node column and no node filter
  await expect(panel.getByTestId('events-table').locator('thead')).not.toContainText('Node');

  await panel.getByTestId('events-copy-rows').click();
  await expect(panel.getByTestId('events-copy-rows')).toContainText('Copied (1)');
  const copied = await page.evaluate(() => (window as unknown as { __copied?: string }).__copied ?? '');
  const lines = copied.trimEnd().split('\n');
  expect(lines[0]).toBe(['Time', 'Severity', 'Source', 'Node', 'Event', 'Event ID', 'User', 'Details'].join('\t'));
  expect(lines).toHaveLength(2);
  const cells = lines[1].split('\t');
  expect(cells).toHaveLength(8);
  expect(cells[3]).toBe(host);
  expect(cells[5]).toBe('7031');
  expect(cells[7]).toContain("'=1+1 Spooler stopped second line");

  // one event as text from its details
  await rows.first().locator('td').first().click();
  await panel.getByTestId('events-copy').click();
  await expect(panel.getByTestId('events-copy')).toContainText('Copied');
  expect(await page.evaluate(() => (window as unknown as { __copied?: string }).__copied ?? '')).toContain('7031');
});
