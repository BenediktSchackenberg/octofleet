import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Remote -> Screen: when the session ends without the page asking (stopped elsewhere, the agent did not
// connect within a minute, the agent went away), the server tells the page why and the page says so. Before,
// the socket closed without a word and the page kept showing "Waiting for the agent to connect...".
// No agent here: the session stays pending until it is stopped.
async function screenPage(page: import('@playwright/test').Page, request: import('@playwright/test').APIRequestContext) {
  const hostname = `e2e-screen-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers, data: { hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows 11 Pro' } } },
  })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();
  await page.goto(`/nodes/${node.id}/screen`, { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  const socket = page.waitForEvent('websocket', (ws) => ws.url().includes('/api/v1/screen/ws/'));
  await page.getByRole('button', { name: 'Start viewing' }).click();
  const ws = await socket;
  await ws.waitForEvent('framereceived', { predicate: (f) => /"type": ?"info"/.test(String(f.payload)) });
  await expect(page.getByText('Waiting for the agent to connect...')).toBeVisible();
  const sessionId = new URL(ws.url()).pathname.split('/').pop()!;
  return { headers, sessionId, ws };
}

test('Remote screen: a session stopped elsewhere ends the wait with a reason', async ({ page, request }) => {
  const { headers, sessionId } = await screenPage(page, request);
  expect((await request.delete(`${API_URL}/api/v1/screen/session/${sessionId}`, { headers })).ok()).toBeTruthy();
  await expect(page.getByText('The screen session was stopped.')).toBeVisible();
  await expect(page.getByText('Waiting for the agent to connect...')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Start viewing' })).toBeVisible();
});

test('Remote screen: the own Stop ends quietly and ends the session on the server', async ({ page, request }) => {
  const { headers, sessionId, ws } = await screenPage(page, request);
  await page.getByRole('button', { name: 'Stop' }).click();
  await expect(page.getByRole('button', { name: 'Start viewing' })).toBeVisible();
  await page.waitForTimeout(1000);
  await expect(page.getByText('The screen session was stopped.')).toHaveCount(0);
  await expect(page.getByText('The connection to the server was lost.')).toHaveCount(0);
  expect(ws.isClosed()).toBe(true);
  const session = await (await request.get(`${API_URL}/api/v1/screen/session/${sessionId}`, { headers })).json();
  expect(session.state).toBe('closed');
});
