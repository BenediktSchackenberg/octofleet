import { test, expect, type APIRequestContext, type Browser, type Page } from '@playwright/test';
import { check, cluster } from './cluster-run-agent';
import { API_URL, getAuthHeaders, runAlone } from './helpers';

// not while spec 146 has Settings -> Failover clusters Off (a run is refused then)
runAlone('failover-clusters');

type Headers = Record<string, string>;
interface Person { id: string; headers: Headers; session: { token: string; user: string } }

/** An account of its own: read and removed are kept per person, and no other spec marks for it */
async function person(request: APIRequestContext, tag: string): Promise<Person> {
  const admin = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const data = { username: `e2e-bell-${tag}`, password: `Bell-${tag}-9!x` };
  const created = await request.post(`${API_URL}/api/v1/users`, { headers: admin, data });
  expect(created.ok()).toBeTruthy();
  const { id } = await created.json();
  expect((await request.post(`${API_URL}/api/v1/users/${id}/roles/admin`, { headers: admin })).ok()).toBeTruthy();
  const login = await (await request.post(`${API_URL}/api/v1/auth/login`, { data })).json();
  return { id, headers: { Authorization: `Bearer ${login.access_token}`, 'Content-Type': 'application/json' },
    session: { token: login.access_token, user: JSON.stringify(login.user) } };
}

/** A browser of this person; `old`: the list an earlier version kept in it */
async function browserOf(browser: Browser, who: Person, scheme: 'light' | 'dark', old?: unknown[]): Promise<Page> {
  const context = await browser.newContext({ storageState: { cookies: [], origins: [] }, colorScheme: scheme, viewport: { width: 1280, height: 900 } });
  const page = await context.newPage();
  await page.goto('/login', { waitUntil: 'domcontentloaded' });
  await page.evaluate(([session, list]) => {
    localStorage.setItem('token', session.token);
    localStorage.setItem('user', session.user);
    localStorage.setItem('locale', 'en');
    if (list) localStorage.setItem('octofleet-read-alerts', JSON.stringify(list));
  }, [who.session, old] as const);
  return page;
}

/** An alert rule for this node's failed jobs (its channel answers nothing: the alert is kept as "not sent"), and the jobs */
async function failedJobs(request: APIRequestContext, headers: Headers, tag: string, count: number) {
  const hostname = `e2e-bell-${tag}`;
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: { hostname, nodeId: hostname,
    system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' } } } })).ok()).toBeTruthy();
  const nodeId = (await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json()).id as string;
  const channel = (await (await request.post(`${API_URL}/api/v1/alert-channels`, { headers, data: { name: `e2e-bell-${tag}`,
    channel_type: 'discord', config: { webhook_url: 'http://127.0.0.1:9/hook' } } })).json()).id as string;
  const rule = (await (await request.post(`${API_URL}/api/v1/alert-rules`, { headers, data: { name: `e2e-bell-${tag}`, event_type: 'job_failed',
    condition: { hostname }, channel_id: channel, cooldown_minutes: 0 } })).json()).id as string;
  for (let i = 1; i <= count; i++) {
    expect((await request.post(`${API_URL}/api/v1/jobs`, { headers, data: { name: `Backup ${i} of ${count}`, targetType: 'device', targetId: nodeId,
      commandType: 'run', commandData: { command: ['hostname'] } } })).ok()).toBeTruthy();
  }
  for (let done = 0; done < count;) { // a poll hands out some of them at a time
    const jobs = (await (await request.get(`${API_URL}/api/v1/jobs/pending/${hostname}`, { headers })).json()).jobs as { instanceId: string }[];
    expect(jobs.length).toBeGreaterThan(0);
    for (const job of jobs) {
      await request.post(`${API_URL}/api/v1/jobs/instances/${job.instanceId}/start`, { headers });
      expect((await request.post(`${API_URL}/api/v1/jobs/instances/${job.instanceId}/result`, { headers,
        data: { success: false, exitCode: 1, stdout: '', stderr: 'no space left' } })).ok()).toBeTruthy();
    }
    done += jobs.length;
  }
  const remove = async () => {
    await request.delete(`${API_URL}/api/v1/alert-rules/${rule}`, { headers });
    await request.delete(`${API_URL}/api/v1/alert-channels/${channel}`, { headers });
  };
  return { hostname, nodeId, remove };
}

const listed = async (request: APIRequestContext, who: Person, params = '') =>
  (await (await request.get(`${API_URL}/api/v1/notices/all?limit=200${params}`, { headers: who.headers })).json()) as
    { all: number; unread: number; notices: { id: string; kind: string; read: boolean; data: { event?: string } }[] };

for (const scheme of ['light', 'dark'] as const) {
test(`notifications: a click counts, removed is gone, the page has them all (${scheme})`, async ({ browser, request }) => {
  test.setTimeout(120_000);
  const tag = `${scheme[0]}${Date.now()}`;
  const anna = await person(request, tag);
  const { clusterId, name, first, windows, headers } = await cluster(request, tag);
  const { hostname, nodeId, remove } = await failedJobs(request, headers, tag, 3);
  let page: Page | null = null, other: Page | null = null;
  try {
    // a run of hers that ended
    const started = await request.post(`${API_URL}/api/v1/clusters/${clusterId}/runs`, { headers: anna.headers, data: { mode: 'confirm' } });
    expect(started.ok()).toBeTruthy();
    const runId = (await started.json()).id as string;
    expect(await check(request, first)).toBe('drain');
    await request.post(`${API_URL}/api/v1/cluster-runs/${runId}/stop`, { headers: anna.headers, data: { reason: 'example' } });
    await expect.poll(async () => (await listed(request, anna)).unread, { timeout: 15_000 }).toBe(4);

    page = await browserOf(browser, anna, scheme);
    const bell = page.getByTestId('notifications-bell'), panel = page.getByTestId('notifications-panel');
    // only this test's entries: everybody sees the alerts of the others too (older than her account: read)
    const jobs = panel.getByTestId('notification-job_failed').filter({ hasText: hostname }), run = panel.getByTestId('notification-run-stopped');
    await page.goto('/nodes', { waitUntil: 'domcontentloaded' });
    await expect(bell).toHaveText('4', { timeout: 20_000 });

    // the popup's button opens the run: it is read, the entry stays
    await page.locator('[data-sonner-toast]').filter({ hasText: name }).getByRole('button', { name: 'Open run' }).click();
    await expect(page).toHaveURL(new RegExp(`/runs/${runId}$`));
    await expect(bell).toHaveText('3');

    // a click on an entry: its page, one less, dimmed
    await bell.click();
    await expect(jobs).toHaveCount(3);
    await expect(run).toHaveAttribute('data-read', 'true');
    await jobs.first().getByRole('link').click();
    await expect(page).toHaveURL(new RegExp(`/nodes/${nodeId}$`));
    await expect(bell).toHaveText('2');
    await bell.click();
    await expect(jobs.first()).toHaveAttribute('data-read', 'true');
    await expect(jobs.nth(1)).toHaveAttribute('data-read', 'false');
    await expect(panel).toHaveCSS('opacity', '1');
    await page.screenshot({ path: `screenshots/notifications-bell-${scheme}.png` });

    // the x, with the keyboard: gone, and the focus is on the next one
    const x = jobs.first().getByRole('button', { name: 'Remove: Job failed' });
    await x.focus();
    await page.keyboard.press('Enter');
    await expect(jobs).toHaveCount(2);
    await expect(jobs.first().getByTestId('notice-remove')).toBeFocused();
    await expect(bell).toHaveText('2');

    // another browser of the same person, and another person
    other = await browserOf(browser, anna, scheme);
    await other.goto('/nodes', { waitUntil: 'domcontentloaded' });
    await expect(other.getByTestId('notifications-bell')).toHaveText('2', { timeout: 20_000 });
    await other.getByTestId('notifications-bell').click();
    await expect(other.getByTestId('notification-job_failed').filter({ hasText: hostname })).toHaveCount(2);

    // a second run waits for her: it counts whatever she clicks, and has no x
    const second = (await (await request.post(`${API_URL}/api/v1/clusters/${clusterId}/runs`, { headers: anna.headers, data: { mode: 'confirm' } })).json()).id as string;
    expect(await check(request, first)).toBe('drain');
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(bell).toHaveText('3', { timeout: 20_000 });
    await bell.click();
    const waits = panel.getByTestId('notification-run-waiting');
    await expect(waits.getByTestId('notice-remove')).toHaveCount(0);
    await panel.getByTestId('notifications-mark-all').click();
    await expect(bell).toHaveText('1');
    await expect(panel.getByTestId('notifications-mark-all')).toHaveCount(0);

    // the page behind "Show all": everything the bell knows
    await panel.getByRole('link', { name: 'Show all notifications' }).click();
    await expect(page).toHaveURL(/\/notifications$/);
    const rows = page.getByTestId('notice-row').filter({ hasText: tag });
    await expect(rows).toHaveCount(4);
    await expect(rows.first()).toContainText(`Cluster run of ${name} waits for you`);
    await expect(rows.first()).toContainText('Waits for you');
    await expect(rows.first().getByRole('button')).toHaveCount(0);
    await expect(rows.first().getByRole('link', { name, exact: true })).toHaveAttribute('href', `/clusters/${clusterId}`);
    await expect(rows.last().getByRole('link', { name: hostname, exact: true })).toHaveAttribute('href', `/nodes/${nodeId}`);
    await page.locator('[data-sonner-toast] [data-close-button]').first().click();
    await expect(page.locator('[data-sonner-toast]')).toHaveCount(0);
    await page.screenshot({ path: `screenshots/notifications-page-${scheme}.png` });

    await expect(page.getByTestId('notices-mark-all')).toBeDisabled(); // only the waiting run is left

    // search (a title in the reader's language, a cluster), kind, unread - in the URL
    await page.getByTestId('notices-search').fill('job fail');
    await expect(rows).toHaveCount(2);
    await expect(page).toHaveURL(/q=job\+fail/);
    await page.getByTestId('notices-search').fill(name.toLowerCase());
    await expect(rows).toHaveCount(2);
    await page.getByTestId('notices-search-clear').click();
    await page.getByTestId('notices-kind').selectOption('alert');
    await expect(rows).toHaveCount(2);
    await page.getByTestId('notices-kind').selectOption('');
    await page.getByRole('tab', { name: 'Unread (1)' }).click();
    await expect(rows).toHaveCount(1);
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(rows).toHaveCount(1);

    // it ends while its page is open: read. Then removed on the page: the bell knows at once
    await rows.first().getByRole('link').first().click();
    await expect(page).toHaveURL(new RegExp(`/runs/${second}$`));
    await expect(bell).toHaveText('1');
    await request.post(`${API_URL}/api/v1/cluster-runs/${second}/stop`, { headers: anna.headers, data: { reason: 'example' } });
    await expect(bell).toHaveText('', { timeout: 25_000 });
    await page.goto('/notifications', { waitUntil: 'domcontentloaded' });
    await expect(rows).toHaveCount(4);
    await rows.first().getByRole('button', { name: /^Remove: / }).click();
    await expect(rows).toHaveCount(3);
    await bell.click();
    await expect(panel.locator('li').filter({ hasText: tag })).toHaveCount(3);
    await bell.click();

    // both ways between the two pages; phone width
    await page.getByRole('link', { name: 'Alert rules and channels' }).click();
    await expect(page).toHaveURL(/\/alerts$/);
    await page.getByRole('link', { name: 'All notifications' }).click();
    await expect(page).toHaveURL(/\/notifications\?kind=alert$/);
    await page.setViewportSize({ width: 360, height: 740 });
    await expect(rows).toHaveCount(2);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.waitForTimeout(500); // the page's fade-in, for the picture only
    await page.screenshot({ path: `screenshots/notifications-page-phone-${scheme}.png` });
    await bell.click();
    await expect(panel).toHaveCSS('opacity', '1');
    const box = (await panel.boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(360);
    await page.screenshot({ path: `screenshots/notifications-bell-phone-${scheme}.png` });
  } finally {
    await page?.context().close();
    await other?.context().close();
    await remove();
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers, maxRetries: 2 });
    await request.delete(`${API_URL}/api/v1/users/${anna.id}`, { headers });
  }
});
}

test('notifications: the list a browser kept goes to the server once; more than a page', async ({ browser, request }) => {
  test.setTimeout(120_000);
  const tag = `o${Date.now()}`;
  const ben = await person(request, tag);
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const { remove } = await failedJobs(request, headers, tag, 53);
  let page: Page | null = null;
  try {
    await expect.poll(async () => (await listed(request, ben)).unread, { timeout: 30_000 }).toBe(53);
    const ids = (await listed(request, ben)).notices.slice(0, 53).map((n) => n.id);
    page = await browserOf(browser, ben, 'light', [...ids.slice(0, 50), `${crypto.randomUUID()}:end`, 'junk', 7]);
    await page.goto(`/notifications?q=${tag}`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('notifications-bell')).toHaveText('3', { timeout: 20_000 });
    expect(await page.evaluate(() => localStorage.getItem('octofleet-read-alerts'))).toBeNull();
    expect((await listed(request, ben)).notices.filter((n) => !n.read).map((n) => n.id)).toEqual(ids.slice(50));

    const rows = page.getByTestId('notice-row');
    await expect(rows).toHaveCount(50);
    await page.getByRole('button', { name: 'Next' }).click();
    await expect(rows).toHaveCount(3);
    await rows.first().getByTestId('notice-mark-read').click();
    await expect(page.getByTestId('notifications-bell')).toHaveText('2');
    await expect(page.getByRole('tab', { name: 'Unread (2)' })).toBeVisible();
    await expect(page.getByTestId('notices-mark-all')).toHaveCount(0); // it would mark more than the search shows
    await page.getByTestId('notices-search-clear').click();
    await page.getByTestId('notices-mark-all').click();
    await expect(page.getByTestId('notifications-bell')).toHaveText('');
    await expect(page.getByTestId('notices-mark-all')).toBeDisabled();
  } finally {
    await page?.context().close();
    await remove();
    await request.delete(`${API_URL}/api/v1/users/${ben.id}`, { headers });
  }
});
