import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Remote -> Shell -> Start shell: the page sends its token as the first websocket message, which the server
// did not read (it closed the connection: "WebSocket connection failed"), and xterm's styles were not loaded,
// so its measuring text ("hhhh...") showed above the banner. No agent here: the session stays pending.
test('Remote shell: Start shell connects to the server and shows no measuring text', async ({ page, request }) => {
  const hostname = `e2e-shell-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers, data: { hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Standard' } } },
  })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();

  await page.goto(`/nodes/${node.id}/shell`, { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  const socket = page.waitForEvent('websocket', (ws) => ws.url().includes('/api/v1/shell/ws/'));
  await page.getByRole('button', { name: 'Start shell' }).click();
  const ws = await socket;
  expect(ws.url()).not.toContain('token=');                  // the token is not in the URL
  // the server accepts it and answers with the session's state
  await ws.waitForEvent('framereceived', { predicate: (f) => String(f.payload).includes('"type": "info"') || String(f.payload).includes('"type":"info"') });
  await expect(page.getByText('Connecting to')).toBeVisible();
  // the title names the node, not its UUID
  await expect(page.getByRole('heading', { name: `Remote shell: ${hostname}` })).toBeVisible();
  await page.waitForTimeout(1500);
  await expect(page.getByText('WebSocket connection failed')).toHaveCount(0);
  expect(ws.isClosed()).toBe(false);
  // xterm's measuring spans exist but are hidden by its stylesheet
  const measure = page.locator('.xterm-char-measure-element').first();
  await expect(measure).toBeAttached();
  await expect(measure).toBeHidden();
  await page.getByRole('button', { name: 'Stop shell' }).click();
  // the user's own Stop is no error: no red banner with the server's reason code
  await expect(page.getByRole('button', { name: 'Start shell' })).toBeVisible();
  await page.waitForTimeout(1500);
  await expect(page.getByText('user_stopped')).toHaveCount(0);
});
