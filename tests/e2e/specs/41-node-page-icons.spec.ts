import { test, expect, type Page } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Icons, not emojis, on the node page's tabs and its sub-pages (Live, Shell, Screen, Terminal), and the
// Windows logo in the fleet tree and the nodes grid, like Fleet updates and the dashboard: emojis looked
// different on every system and clashed with the theme.

// the layout's <main> (it holds the fleet tree too); some pages have a <main> of their own inside it.
// The Linux penguin stays on purpose (OS mark in the fleet tree and the nodes grid).
async function noEmoji(page: Page) {
  const text = await page.locator('main').first().innerText();
  expect((text.match(/\p{Extended_Pictographic}/gu) ?? []).filter((e) => e !== '🐧')).toEqual([]);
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

  // Updates tab: search and install buttons; every tab of the page has its icon
  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const tabs = page.getByRole('tablist').first().getByRole('tab');  // the page's tabs, not a tab's own
  await expect(tabs.first()).toBeVisible();
  const tabCount = await tabs.count();
  expect(tabCount).toBe(8);  // Linux node: no Events tab; Hardware and Network are sections of Overview
  for (let i = 0; i < tabCount; i++) await expect(tabs.nth(i).locator('svg')).toHaveCount(1);
  // one row of tabs on a usual desktop width (menu and fleet tree take ~480 px with padding; with the
  // Sensors tab the row wraps below ~1500 px)
  await page.setViewportSize({ width: 1600, height: 900 });
  const tops = new Set(await Promise.all(Array.from({ length: tabCount }, async (_, i) => Math.round((await tabs.nth(i).boundingBox())!.y))));
  expect(tops.size).toBe(1);
  await page.setViewportSize({ width: 1280, height: 720 });
  // header: the remote tools in one menu, the rarer actions behind "More actions" (move to group: a
  // second view with the groups)
  await page.getByRole('button', { name: 'Remote' }).click();
  await expect(page.getByRole('menuitem')).toHaveCount(2);  // Shell, Screen
  await page.keyboard.press('Escape');
  await expect(page.getByRole('menuitem')).toHaveCount(0);
  await page.getByRole('button', { name: 'More actions' }).click();
  await expect(page.getByRole('menuitem', { name: 'Run command or script…' })).toBeVisible();
  await page.getByRole('menuitem', { name: 'Move to group' }).click();
  await expect(page.getByRole('menuitem', { name: 'Run command or script…' })).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('menuitem')).toHaveCount(0);
  const search = page.getByRole('button', { name: 'Search for updates' });
  await expect(search).toBeVisible();
  await expect(search.locator('svg')).toHaveCount(1);
  await expect(page.getByRole('button', { name: /^Install/ }).first().locator('svg')).toHaveCount(1);
  await noEmoji(page);

  // retired tabs: old links open the tab that holds their content now, and the URL follows
  for (const [old, tab, heading] of [['monitoring', 'Sensors', 'Event sensors'], ['browser', 'Security', 'Browsers'],
                                     ['history', 'Overview', null], ['hardware', 'Overview', null],
                                     ['network', 'Overview', null]] as const) {
    await page.goto(`/nodes/${hostname}?tab=${old}`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('tab', { name: tab, exact: true })).toHaveAttribute('aria-selected', 'true');
    // the default tab is not written to the URL
    if (tab === 'Overview') await expect(page).not.toHaveURL(/tab=/);
    else await expect(page).toHaveURL(new RegExp(`tab=${tab.toLowerCase()}`));
    if (heading === 'Event sensors') await expect(page.getByRole('heading', { name: heading })).toBeVisible();
    if (heading === 'Browsers') await expect(page.getByRole('heading', { name: heading })).toHaveCount(0);  // browser data is not shown any more
  }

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
  ]) {
    await page.goto(`/nodes/${hostname}/${path}`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { name: heading })).toBeVisible();
    await expect(page.getByRole('heading', { name: heading }).locator('svg')).toHaveCount(1);
    await expect(page.getByRole('button', { name: start }).locator('svg')).toHaveCount(1);
    await noEmoji(page);
  }
  // Screen on this Linux node: the reason instead of a Start button (see 106-linux-screen-unavailable)
  await page.goto(`/nodes/${hostname}/screen`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: `Screen view: ${hostname}` }).locator('svg')).toHaveCount(1);
  await expect(page.getByTestId('screen-unavailable')).toBeVisible();
  await noEmoji(page);
  await page.goto(`/nodes/${hostname}/terminal`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Remote terminal' })).toBeVisible();
  await noEmoji(page);

  // fleet tree (OS families) and the nodes grid: OS logos
  await page.goto(`/nodes?q=${hostname}`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('nav [data-os="linux"]').first()).toBeVisible();
  const grid = page.getByRole('button', { name: /grid/i });
  if (await grid.count()) await grid.first().click();
  await noEmoji(page);
});
