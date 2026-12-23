import { test, expect, type BrowserContext, type Page } from '@playwright/test';
import http from 'node:http';
import type { AddressInfo } from 'node:net';

// R6-8: a page's data stayed "Loading" for seconds while other tabs were open. Each tab held its own live stream
// (/admin/agent-live) and over HTTP/1.1 a browser opens at most 6 connections to one host and port: 6 tabs took
// them all, every other request waited. Here the API is a real HTTP/1.1 server (routed requests use no sockets).
// The measurement: how many streams are open with 6 tabs, and how long one more request takes.

const user = { id: 'live-user', username: 'live', is_active: true, is_superuser: true, roles: ['admin'] };
let server: http.Server;
let api = '';
const open = new Set<http.ServerResponse>();

test.beforeAll(async () => {
  server = http.createServer((req, res) => {
    const path = new URL(req.url ?? '/', 'http://x').pathname;
    const cors = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': '*', 'Access-Control-Allow-Methods': '*' };
    if (req.method === 'OPTIONS') { res.writeHead(204, cors); res.end(); return; }
    if (path.endsWith('/admin/agent-live')) {
      res.writeHead(200, { ...cors, 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' });
      res.write(': open\n\n');
      open.add(res);
      req.on('close', () => open.delete(res));
      return;
    }
    const body = path.endsWith('/auth/me') ? user : path.endsWith('/auth/permissions') ? { permissions: ['*'] }
      : path.endsWith('/ping') ? { ok: true } : /\/(alerts|alert-history|groups|tags|packages)$/.test(path) ? [] : {};
    res.writeHead(200, { ...cors, 'Content-Type': 'application/json' });
    res.end(JSON.stringify(body));
  });
  await new Promise<void>((done) => server.listen(0, '127.0.0.1', done));
  api = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});

test.afterAll(async () => {
  for (const res of open) res.destroy();
  server.closeAllConnections();
  await new Promise((done) => server.close(done));
});

async function tabs(context: BrowserContext, count: number): Promise<Page[]> {
  await expect.poll(() => open.size, { timeout: 10_000 }).toBe(0);  // the previous test's tabs are gone
  await context.addInitScript(({ account, url }) => {
    localStorage.setItem('token', 'synthetic-live-token');
    localStorage.setItem('user', JSON.stringify(account));
    localStorage.setItem('locale', 'en');
    (window as unknown as { __OCTOFLEET_CONFIG__: { apiUrl: string } }).__OCTOFLEET_CONFIG__ = { apiUrl: url };
  }, { account: user, url: api });
  await context.route('**/runtime-config.js', (route) => route.fulfill({ contentType: 'application/javascript',
    body: `window.__OCTOFLEET_CONFIG__ = { apiUrl: ${JSON.stringify(api)} };` }));
  const pages: Page[] = [];
  for (let i = 0; i < count; i++) {
    const page = await context.newPage();
    await page.goto('/settings');
    // hydrated and logged in: the permissions request goes out in the same commit that subscribes the live stream
    await page.waitForFunction(() => performance.getEntriesByType('resource').some((e) => e.name.includes('/auth/permissions')));
    pages.push(page);
  }
  return pages;
}

/** One more request of a tab while the others are open: its time in ms, or -1 when it did not finish in 4 s */
async function oneMoreRequest(page: Page): Promise<number> {
  return page.evaluate(async (url) => {
    const started = performance.now();
    try {
      await fetch(`${url}/api/v1/ping`, { signal: AbortSignal.timeout(4000), cache: 'no-store' });
      return Math.round(performance.now() - started);
    } catch {
      return -1;
    }
  }, api);
}

/** As if the user switched away from the tab (headless tabs are all visible) */
async function hide(page: Page) {
  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
    document.dispatchEvent(new Event('visibilitychange'));
  });
}

test('R6-8: six tabs share one live stream, and one more request does not wait', async ({ context }) => {
  const pages = await tabs(context, 6);
  await expect.poll(() => open.size, { timeout: 15_000 }).toBe(1);
  await pages[0].waitForTimeout(2500);  // a lease turn: still one
  expect(open.size).toBe(1);
  const ms = await oneMoreRequest(pages[5]);
  console.log(`R6-8 measurement: 6 tabs -> ${open.size} live stream(s), one more request ${ms} ms`);
  expect(ms).toBeGreaterThanOrEqual(0);
  expect(ms).toBeLessThan(1000);

  // the leader is hidden: another tab takes the stream over; all hidden: none is open
  for (const page of pages) await hide(page);
  await expect.poll(() => open.size, { timeout: 10_000 }).toBe(0);
  await pages[3].evaluate(() => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await expect.poll(() => open.size, { timeout: 10_000 }).toBe(1);
});

test('R6-8: a message of the shared stream reaches every tab', async ({ context }) => {
  const pages = await tabs(context, 3);
  await expect.poll(() => open.size, { timeout: 15_000 }).toBe(1);
  for (const res of open) res.write(`data: ${JSON.stringify({ type: 'agent_offline', hostname: 'ws-0042' })}\n\n`);
  // the leader shows it from its stream, the others from the leader's broadcast
  // (once per tab: the leader does not show its own broadcast again)
  await Promise.all(pages.map((page) => expect(page.locator('[data-sonner-toast]').filter({ hasText: 'Agent offline' })
    .filter({ hasText: 'ws-0042' })).toHaveCount(1)));
});
