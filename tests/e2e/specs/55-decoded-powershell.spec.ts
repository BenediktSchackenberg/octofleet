import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// PowerShell's -EncodedCommand (Base64 of UTF-16LE): a button under the job's command and under a process
// command line on the Events page decodes it when asked - in the browser, nothing is run - with Copy and Hide.
const SCRIPT = "Get-Service Spooler | Restart-Service\r\nWrite-Output 'Grüße'";
const encoded = Buffer.from(SCRIPT, 'utf16le').toString('base64');

test('a job with -EncodedCommand shows the decoded script', async ({ page, request }) => {
  const host = `E2E-ENC-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/system`, {
    headers, data: { hostname: host, nodeId: host, os: { name: 'Microsoft Windows Server 2025 Standard' } },
  })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${host}`, { headers })).json();
  const created = await request.post(`${API_URL}/api/v1/jobs`, {
    headers, data: { name: 'e2e encoded', targetType: 'device', targetId: node.id, commandType: 'run',
      commandData: { command: ['powershell.exe', '-NoProfile', '-EncodedCommand', encoded] } },
  });
  expect(created.ok()).toBeTruthy();
  const job = await created.json();

  await page.goto(`/jobs/${job.id}`, { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  // not decoded until asked
  await expect(page.getByTestId('decoded-powershell')).toHaveCount(0);
  await page.getByTestId('decode-powershell').click();
  const decoded = page.getByTestId('decoded-powershell');
  await expect(decoded).toContainText('Get-Service Spooler | Restart-Service');
  await expect(decoded).toContainText("Write-Output 'Grüße'");
  await expect(decoded).toContainText('Nothing was run');
  await page.getByTestId('decoded-powershell-hide').click();
  await expect(page.getByTestId('decoded-powershell')).toHaveCount(0);
  await expect(page.getByTestId('decode-powershell')).toBeVisible();
});

test('a process command line with -enc on the Events page shows the decoded script; others do not', async ({ page, request }) => {
  const host = `E2E-ENCEV-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/system`, {
    headers, data: { hostname: host, nodeId: host, os: { name: 'Microsoft Windows Server 2025 Standard' } },
  })).ok()).toBeTruthy();
  const now = Date.now();
  const events = [
    { event_type: 'process.create', node_id: host, timestamp: new Date(now - 60_000).toISOString(), user: { username: 'SYSTEM' },
      process: { name: 'powershell.exe', command_line: `"powershell.exe" -nop -w hidden -enc ${encoded}` } },
    { event_type: 'process.create', node_id: host, timestamp: new Date(now - 120_000).toISOString(), user: { username: 'SYSTEM' },
      process: { name: 'powershell.exe', command_line: 'powershell.exe -ExecutionPolicy Bypass -File C:\\scripts\\x.ps1' } },
  ];
  expect((await request.post(`${API_URL}/api/v1/ingest/events/normalized`, { headers, data: { events } })).ok()).toBeTruthy();

  await page.goto('/events', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/events?node=${host}`, { waitUntil: 'domcontentloaded' });
  const rows = page.getByTestId('events-row');
  await expect(rows).toHaveCount(2);

  await rows.nth(0).locator('td').first().click();
  await page.getByTestId('decode-powershell').click();
  const decoded = page.getByTestId('decoded-powershell');
  await expect(decoded).toContainText('Get-Service Spooler | Restart-Service');
  await expect(page.getByTestId('decoded-powershell-copy')).toBeVisible();

  // -ExecutionPolicy starts with -e too, but is no encoded command
  await rows.nth(0).locator('td').first().click();
  await rows.nth(1).locator('td').first().click();
  await expect(page.getByTestId('events-details')).toContainText('-ExecutionPolicy Bypass');
  await expect(page.getByTestId('decode-powershell')).toHaveCount(0);
});
