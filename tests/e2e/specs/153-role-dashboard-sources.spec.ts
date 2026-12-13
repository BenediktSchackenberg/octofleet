import { test, expect, type Page } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The Operator, Auditor and Viewer dashboards: each card's number comes from the source of the list it links to
// (Jobs, Fleet updates, Vulnerabilities, Nodes, Audit log) and opens that list. Before, "Patch compliance" was the
// share of low findings, "Open findings" came from a route that does not exist (always 0) and "Running jobs" counted
// only runs created in the last 24 h. Light and dark.
async function api<T>(request: import('@playwright/test').APIRequestContext, path: string): Promise<T> {
  const r = await request.get(`${API_URL}/api/v1${path}`, { headers: await getAuthHeaders() });
  expect(r.ok(), `${path}: ${r.status()}`).toBeTruthy();
  return r.json() as Promise<T>;
}

async function viewAs(page: Page, role: 'Operator' | 'Auditor' | 'Viewer') {
  await page.getByRole('button', { name: 'Switch' }).click();
  await page.getByRole('button', { name: role, exact: true }).click();
  await expect(page.getByText(`Viewing as ${role}`)).toBeVisible();
}

const card = (page: Page, label: string) => page.getByRole('link', { name: new RegExp(`^${label}: `) });

for (const scheme of ['light', 'dark'] as const) {
test(`Role dashboards: every number from its list's source, linked to it (${scheme})`, async ({ page, request }) => {
  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/', { waitUntil: 'domcontentloaded' });

  // the sources, read once; the test data does not change jobs or updates while the page loads
  const summary = await api<{ counts: { total: number; online: number; away: number; offline: number };
    vulnerabilities: { total: number; critical: number; high: number } }>(request, '/dashboard/summary');
  const jobs = (await api<{ counts: { failed: number; running: number } }>(request, '/jobs?since_hours=24&limit=1')).counts;
  const updates = await api<{ nodes: number; current: number }>(request, '/patches/fleet/summary');
  const audit = await api<{ total: number }>(request, '/audit?limit=1');

  await viewAs(page, 'Operator');
  await expect(card(page, 'Failed jobs \\(24 h\\)')).toHaveAttribute('href', '/jobs?status=failed&range=24h');
  await expect(card(page, 'Failed jobs \\(24 h\\)')).toHaveAccessibleName(`Failed jobs (24 h): ${jobs.failed}`);
  await expect(card(page, 'Running jobs')).toHaveAccessibleName(`Running jobs: ${jobs.running}`);
  await expect(card(page, 'Running jobs')).toHaveAttribute('href', '/jobs?status=running');
  await expect(card(page, 'Offline nodes')).toHaveAccessibleName(`Offline nodes: ${summary.counts.offline}`);
  await expect(card(page, 'Offline nodes')).toHaveAttribute('href', '/nodes?status=offline');
  await expect(card(page, 'Open findings')).toHaveAccessibleName(`Open findings: ${summary.vulnerabilities.total}`);
  await expect(card(page, 'Open findings')).toHaveAttribute('href', '/vulnerabilities');
  const percent = updates.nodes > 0 ? Math.round((updates.current / updates.nodes) * 100) : 100;
  const gauge = card(page, 'Updates: nodes up to date');
  await expect(gauge).toHaveAccessibleName(`Updates: nodes up to date: ${percent}%`);
  await expect(gauge).toHaveAttribute('href', '/patches/updates');
  await expect(gauge).toContainText(`${updates.current} of ${updates.nodes} nodes up to date (Fleet updates)`);
  await expect(page.getByText('Patch compliance')).toHaveCount(0);
  await page.screenshot({ path: `screenshots/dashboard-operator-${scheme}.png` });

  await viewAs(page, 'Auditor');
  await expect(card(page, 'Critical findings')).toHaveAttribute('href', '/vulnerabilities?tab=nodes&severity=critical');
  await expect(card(page, 'Critical findings')).toHaveAccessibleName(`Critical findings: ${summary.vulnerabilities.critical}`);
  await expect(card(page, 'Total findings')).toHaveAccessibleName(`Total findings: ${summary.vulnerabilities.total}`);
  await expect(card(page, 'Audit events')).toHaveAccessibleName(`Audit events: ${audit.total}`);
  await expect(card(page, 'Audit events')).toHaveAttribute('href', '/audit');

  await viewAs(page, 'Viewer');
  await expect(card(page, 'Total Nodes')).toHaveAccessibleName(`Total Nodes: ${summary.counts.total}`);
  await expect(card(page, 'Total Nodes')).toHaveAttribute('href', '/nodes');

  // a card opens its list
  await viewAs(page, 'Operator');
  await card(page, 'Running jobs').click();
  await expect(page).toHaveURL(/\/jobs\?status=running$/);
});
}
