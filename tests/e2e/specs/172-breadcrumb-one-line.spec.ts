import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The top bar's breadcrumb on a node page with a long hostname: at 360 px (a phone) and 560 px it broke the name letter
// by letter. The name stays on one line, cut with an ellipsis, the full name on hover; at 560 px "Nodes" before it stays
// whole. Narrower (490 px, 360 px) there is no room for it: it is hidden with its arrow, never an arrow alone.
// The locators are the bar's structure (header > nav > crumb > label), not test ids, so the check also runs on a page
// from before the fix.
for (const width of [360, 490, 560]) {
for (const scheme of ['light', 'dark'] as const) {
test(`breadcrumb: a long node name stays on one line (${width} px, ${scheme})`, async ({ page, request }) => {
  const tag = `${width}${scheme[0]}-${Date.now()}`;
  const hostname = `e2e-crumb-${tag}-fileserver-cluster-node-01.corp.example.test`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' } } } })).ok()).toBeTruthy();
  const nodeId = (await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json()).id as string;

  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width, height: 800 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${nodeId}`, { waitUntil: 'domcontentloaded' });
  const nav = page.locator('header nav').first();
  const crumbs = nav.locator(':scope > span');
  const name = crumbs.last().locator(':scope > :last-child');
  await expect(name).toHaveText(hostname);   // the page reported the hostname (not the id)
  await expect(crumbs.first().locator(':scope > :last-child')).toHaveText('Nodes');

  // one line: the name's box is one line high, and so is "Nodes"
  const lines = async (locator: typeof name) => locator.evaluate((el) => {
    const style = getComputedStyle(el);
    return Math.round(el.getBoundingClientRect().height / parseFloat(style.lineHeight));
  });
  expect(await lines(name)).toBe(1);
  // each arrow has a readable label behind it: a crumb is shown with at least 1 rem of its text or not at all
  const widths = await crumbs.evaluateAll((els) => els.filter((el) => el.getBoundingClientRect().width > 0)
    .map((el) => el.lastElementChild!.getBoundingClientRect().width));
  for (const w of widths) expect(w).toBeGreaterThanOrEqual(16);
  if (width >= 560) expect(await lines(crumbs.first().locator(':scope > :last-child'))).toBe(1);
  else await expect(crumbs.first()).toBeHidden();
  // cut with an ellipsis, the full name on hover; at 560 px "Nodes" itself is not cut
  await expect(name).toHaveAttribute('title', hostname);
  expect(await name.evaluate((el) => getComputedStyle(el).textOverflow)).toBe('ellipsis');
  expect(await name.evaluate((el) => el.scrollWidth > el.clientWidth)).toBe(true);
  if (width >= 560) expect(await crumbs.first().locator(':scope > :last-child').evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  // the bar keeps its height: nothing pushed below it
  expect((await page.locator('header').first().boundingBox())!.height).toBeLessThanOrEqual(41);
  await page.locator('header').first().screenshot({ path: `screenshots/breadcrumb-${width}-${scheme}.png` });
});
}
}
