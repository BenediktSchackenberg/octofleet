import { test, expect, type Browser, type Page } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The sidebar, the Settings page and Ctrl K are built from one list of pages (lib/navigation.ts), each with the
// permission to read it. For every built-in role: the three show the same pages, and none of these pages is refused.
const GROUPS = ['Fleet', 'Deploy', 'Secure', 'Operate', 'Provision', 'Admin'];

// Extras the page leaves out when the user may not read them: group names in a filter, the dashboard's Updates card
const OPTIONAL = ['/api/v1/groups', '/api/v1/patches/fleet/summary'];

const headers = async () => ({ ...(await getAuthHeaders()), 'Content-Type': 'application/json' });

async function signIn(browser: Browser, request: Parameters<Parameters<typeof test>[2]>[0]['request'], role: string) {
  const name = `e2e-menu-${role}-${Date.now()}`;
  const password = `Menu-${Date.now()}9!`;
  const created = await request.post(`${API_URL}/api/v1/users`, { headers: await headers(), data: { username: name, password } });
  expect(created.ok()).toBeTruthy();
  const id = (await created.json()).id as string;
  expect((await request.post(`${API_URL}/api/v1/users/${id}/roles/${role}`, { headers: await headers() })).ok(), role).toBeTruthy();
  const context = await browser.newContext({ storageState: { cookies: [], origins: [] } });
  const page = await context.newPage();
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/login');
  await page.locator('input[type="text"], input[name="username"]').first().fill(name);
  await page.locator('input[type="password"], input[name="password"]').first().fill(password);
  await page.click('button[type="submit"]');
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 15000 });
  return { page, done: async () => { await context.close(); await request.delete(`${API_URL}/api/v1/users/${id}`, { headers: await headers() }); } };
}

const sidebar = (page: Page) => page.locator('nav:has([data-nav-group])').first();

// the sidebar before it has groups
const sidebar0 = (page: Page) => page.locator('nav:has(a[href="/tasks"])').first();

/** name -> address of every entry of the sidebar, group by group */
async function sidebarPages(page: Page): Promise<Map<string, string>> {
  const found = new Map<string, string>();
  await expect(sidebar(page).locator('[data-nav-group="Admin"]')).toBeVisible(); // every built-in role has it; the permissions have arrived
  for (const group of GROUPS) {
    const entry = sidebar(page).locator(`[data-nav-group="${group}"]`);
    if (await entry.count() === 0) continue;
    await entry.click();
    await expect(entry).toHaveAttribute('data-active', 'true');
    for (const link of await sidebar(page).locator('a[href^="/"]:not([data-nav-group])').all()) {
      // the first line: a red number (failed jobs) may follow the name
      found.set((await link.innerText()).trim().split('\n')[0], (await link.getAttribute('href'))!);
    }
  }
  return found;
}

for (const role of ['viewer', 'auditor', 'operator', 'admin']) {
  test(`menu: every link the ${role} sees opens a page the ${role} may read`, async ({ browser, request }) => {
    test.setTimeout(240000);
    const { page, done } = await signIn(browser, request, role);
    const pages = await sidebarPages(page);
    expect(pages.size).toBeGreaterThan(10);
    expect([...pages.values()], 'Audit is on the Settings page').not.toContain('/audit');

    await page.goto('/settings', { waitUntil: 'domcontentloaded' });
    await expect(page.locator('main section a[href^="/"]').first()).toBeVisible();
    const settings = await page.locator('main section a[href^="/"]').evaluateAll((links) => links.map((a) => a.getAttribute('href')!));
    expect(settings.includes('/audit'), 'Audit').toBe(role === 'auditor' || role === 'admin');
    expect(settings.includes('/users'), 'Users').toBe(role === 'admin');

    // Ctrl K offers the same pages, with the same names
    await page.keyboard.press('Control+k');
    const palette = page.getByPlaceholder('Type a command or search nodes...');
    await expect(palette).toBeVisible();
    for (const name of pages.keys()) await expect(page.getByRole('dialog').getByText(name, { exact: true }).first(), name).toBeAttached();
    await page.keyboard.press('Escape');

    const refused: string[] = [];
    page.on('response', (response) => {
      const { pathname } = new URL(response.url());
      if (response.status() === 403 && !OPTIONAL.includes(pathname)) refused.push(`${new URL(page.url()).pathname}: ${response.request().method()} ${pathname}`);
    });
    for (const path of new Set([...pages.values(), ...settings])) {
      await page.goto(path, { waitUntil: 'domcontentloaded' });
      await expect(page.locator('main').first(), path).toBeVisible();
      await page.waitForLoadState('networkidle', { timeout: 8000 }).catch(() => {}); // pages with a live connection never get idle
      expect(new URL(page.url()).pathname, path).toBe(path);
    }
    expect([...new Set(refused)]).toEqual([]);
    await done();
  });
}

test('menu: no link before the server has answered which permissions the user has', async ({ browser, request }) => {
  const { page, done } = await signIn(browser, request, 'auditor');
  let answer = () => {};
  const held = new Promise<void>((resolve) => { answer = resolve; });
  await page.route('**/api/v1/auth/permissions', async (route) => { await held; await route.continue(); });
  await page.goto('/tasks', { waitUntil: 'domcontentloaded' });
  await expect(sidebar0(page).locator('a[href="/tasks"]')).toBeVisible();
  await expect(sidebar0(page).locator('[data-nav-group]')).toHaveCount(0);
  answer();
  await expect(sidebar(page).locator('[data-nav-group="Fleet"]')).toBeVisible();
  await sidebar(page).locator('[data-nav-group="Fleet"]').click();
  await expect(sidebar(page).locator('a[href="/hardware"]')).toBeVisible();
  await expect(sidebar(page).locator('a[href="/groups"]')).toHaveCount(0); // the auditor may not read groups
  await done();
});

test('breadcrumb: by the place in the menu, not by the address', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  const crumbs = page.locator('header nav').first();
  const links = async () => crumbs.locator('a:not([href="/"])').evaluateAll((all) => all.map((a) => [a.textContent, a.getAttribute('href')]));

  await page.goto('/users', { waitUntil: 'domcontentloaded' });
  await expect(crumbs).toHaveText(/Settings.*Users/);
  expect(await links()).toEqual([['Settings', '/settings']]);
  await expect(sidebar(page).locator('a[aria-current="page"]')).toHaveText('Settings');

  await page.goto('/admin/agents', { waitUntil: 'domcontentloaded' });
  await expect(crumbs).toHaveText('Agent Monitor');

  // /patches/deployments is no page: no crumb for it
  await page.goto('/patches/deployments/new', { waitUntil: 'domcontentloaded' });
  await expect(crumbs).toHaveText(/^Patches.*deployment/i);
  expect(await links()).toEqual([['Patches', '/patches']]);
});

test('old addresses lead to the page that replaced them, with their query', async ({ page }) => {
  for (const [from, to] of [
    ['/dashboard', '/'], ['/baselines', '/compliance'], ['/security/monitoring', '/security/profiles'],
    ['/security/retention', '/settings/retention'], ['/without-agent?search=srv', '/discovered?search=srv'],
  ]) {
    await page.goto(from, { waitUntil: 'domcontentloaded' });
    await expect(page, from).toHaveURL((url) => `${url.pathname}${url.search}` === to);
  }
});
