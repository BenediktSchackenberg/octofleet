import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Remote -> Screen while a picture comes: the heading names the node, the counters count, and after the
// session's end or the own Stop the view is blank again (no last picture left on the page).
// The viewer socket is played by the test (routeWebSocket): no agent needed.
async function streamingPage(page: import('@playwright/test').Page, request: import('@playwright/test').APIRequestContext) {
  const hostname = `e2e-screen-view-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers, data: { hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows 11 Pro' } } },
  })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();

  let server: import('@playwright/test').WebSocketRoute | undefined;
  await page.routeWebSocket(/\/api\/v1\/screen\/ws\//, (ws) => { server = ws; });
  await page.goto(`/nodes/${node.id}/screen`, { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { level: 1 })).toContainText(hostname);
  await expect(page.getByRole('heading', { level: 1 })).not.toContainText(node.id);

  // a small real JPEG, made in the page
  const jpeg = await page.evaluate(() => {
    const c = document.createElement('canvas');
    c.width = 64; c.height = 36;
    const ctx = c.getContext('2d')!;
    ctx.fillStyle = '#2a7'; ctx.fillRect(0, 0, 64, 36);
    return c.toDataURL('image/jpeg', 0.8).split(',')[1];
  });

  await page.getByRole('button', { name: 'Start viewing' }).click();
  await expect.poll(() => server !== undefined).toBe(true);
  server!.send(JSON.stringify({ type: 'info', state: 'active' }));
  await expect(page.getByTestId('screen-canvas')).toBeVisible();
  // 10 frames a second for 2.5 s
  for (let i = 0; i < 25; i++) {
    server!.send(JSON.stringify({ type: 'frame', data: jpeg, width: 64, height: 36 }));
    await page.waitForTimeout(100);
  }
  return { server: server!, hostname, jpeg };
}

test('Remote screen: counters count while frames come, the heading names the node', async ({ page, request }) => {
  const { server, jpeg } = await streamingPage(page, request);
  await expect(page.getByText(/^\s*([1-9]\d*) frames$/)).toBeVisible();
  // frames per second while frames keep coming
  let sending = true;
  const more = (async () => {
    while (sending) {
      server.send(JSON.stringify({ type: 'frame', data: jpeg, width: 64, height: 36 }));
      await page.waitForTimeout(100);
    }
  })();
  await expect(page.getByText(/^\s*([1-9]\d*) FPS/)).toBeVisible();
  sending = false;
  await more;
  const size = await page.getByTestId('screen-canvas').evaluate((c: HTMLCanvasElement) => [c.width, c.height]);
  expect(size).toEqual([64, 36]);
});

test('Remote screen: the view is blank after the session ends', async ({ page, request }) => {
  const { server } = await streamingPage(page, request);
  server.send(JSON.stringify({ type: 'closed', reason: 'agent_disconnected' }));
  await expect(page.getByTestId('screen-canvas')).toHaveCount(0);
  await expect(page.getByTestId('screen-blank')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Start viewing' })).toBeVisible();
});

test('Remote screen: the view is blank after the own Stop', async ({ page, request }) => {
  await streamingPage(page, request);
  await page.getByRole('button', { name: 'Stop' }).click();
  await expect(page.getByTestId('screen-canvas')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Start viewing' })).toBeVisible();
  await expect(page.locator('canvas')).toHaveCount(0);
});

// The user chose Stop sharing on the device's card: that is no error - a neutral info line, not red (light and dark)
for (const scheme of ['light', 'dark'] as const) {
  test(`Remote screen: "The user stopped screen sharing" is an info line, not an error (${scheme})`, async ({ page, request }) => {
    await page.emulateMedia({ colorScheme: scheme });
    const { server } = await streamingPage(page, request);
    server.send(JSON.stringify({ type: 'consent', state: 'stopped', user: 'CONTOSO\\anna' }));
    server.send(JSON.stringify({ type: 'closed', reason: 'stopped_by_user' }));
    const info = page.getByTestId('screen-closed-info');
    await expect(info).toHaveText(/The user stopped screen sharing \(CONTOSO\\anna\)\./);
    await expect(info).not.toHaveClass(/red/);
    await expect(page.locator('.text-red-400')).toHaveCount(0);
    await page.screenshot({ path: `screenshots/screen-stopped-by-user-${scheme}.png` });
    // a new session clears the line
    await page.getByRole('button', { name: 'Start viewing' }).click();
    await expect(info).toHaveCount(0);
  });
}
