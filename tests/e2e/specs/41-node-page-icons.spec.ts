import { test, expect, type Page } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Icons, not emojis, on the node page's tabs and its sub-pages (Live, Shell, Screen, Terminal), like
// Fleet updates and the dashboard: emojis looked different on every system and clashed with the theme.

async function noEmoji(page: Page) {
  const text = await page.locator('main').innerText();
  expect(text.match(/\p{Extended_Pictographic}/gu) ?? []).toEqual([]);
}

test('Node page: tabs and sub-pages use icons instead of emojis', async ({ page, request }) => {
  const hostname = `e2e-node-icons-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'Ubuntu 26.04 LTS' } },
    updates: { packageManager: 'apt', totalUpdates: 1, securityUpdates: 0, rebootRequired: false,
               updates: [{ name: 'vim', newVersion: '9.1', security: false }] },
    services: { services: [{ name: 'ssh', loadState: 'loaded', activeState: 'active', subState: 'running', description: 'OpenBSD Secure Shell server' }],
                summary: { total: 1, active: 1, failed: 0, inactive: 0 }, enabledServices: ['ssh'] },
  } })).ok()).toBeTruthy();
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));

  // Updates tab: search and install buttons
  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const search = page.getByRole('button', { name: 'Search for updates' });
  await expect(search).toBeVisible();
  await expect(search.locator('svg')).toHaveCount(1);
  await expect(page.getByRole('button', { name: /^Install/ }).first().locator('svg')).toHaveCount(1);
  await noEmoji(page);

  // Services tab: the card title
  await page.goto(`/nodes/${hostname}?tab=services`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByText('OpenBSD Secure Shell server')).toBeVisible();
  await noEmoji(page);

  // Live view: heading and its tabs
  await page.goto(`/nodes/${hostname}/live`, { waitUntil: 'domcontentloaded' });
  const live = page.getByRole('heading', { name: 'Live view' });
  await expect(live).toBeVisible();
  await expect(live.locator('svg')).toHaveCount(1);
  await expect(page.getByRole('button', { name: 'Overview' }).locator('svg')).toHaveCount(1);
  await noEmoji(page);

  // Remote shell, screen and terminal: headings and start buttons
  for (const [path, heading, start] of [
    ['shell', `Remote shell: ${hostname}`, 'Start shell'],
    ['screen', `Screen view: ${hostname}`, 'Start viewing'],
  ]) {
    await page.goto(`/nodes/${hostname}/${path}`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { name: heading })).toBeVisible();
    await expect(page.getByRole('heading', { name: heading }).locator('svg')).toHaveCount(1);
    await expect(page.getByRole('button', { name: start }).locator('svg')).toHaveCount(1);
    await noEmoji(page);
  }
  await page.goto(`/nodes/${hostname}/terminal`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Remote terminal' })).toBeVisible();
  await noEmoji(page);
});
