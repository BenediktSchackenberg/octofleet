import { test, expect, type Page } from '@playwright/test';

// The Operator, Auditor and Viewer dashboards: each card's number comes from the source of the list it links to
// (Jobs, Fleet updates, Vulnerabilities, Nodes, Audit log) and opens that list. Before, "Patch compliance" was the
// share of low findings, "Open findings" came from a route that does not exist (always 0) and "Running jobs" counted
// only runs created in the last 24 h. Light and dark.
type Summary = { counts: { total: number; online: number; away: number; offline: number };
  vulnerabilities: { total: number; critical: number; high: number } };

/** Switches the view and returns what each source (path -> GET /api/v1<path>) answered the page for it. The cards are
 *  compared with these answers, not with the test's own earlier read: nodes, jobs and audit events change in between
 *  (job upkeep every 2 s, other specs' data with parallel workers), which failed the test now and then
 *  ("Total Nodes: 4" expected, 5 shown). */
async function viewAs(page: Page, role: 'Operator' | 'Auditor' | 'Viewer', paths: string[]): Promise<unknown[]> {
  await page.getByRole('button', { name: 'Switch' }).click();
  const answers = paths.map((path) => page.waitForResponse((r) => r.request().method() === 'GET' && r.ok()
    && r.url().endsWith(`/api/v1${path}`)).then((r) => r.json()));
  await page.getByRole('button', { name: role, exact: true }).click();
  await expect(page.getByText(`Viewing as ${role}`)).toBeVisible();
  return Promise.all(answers);
}

const card = (page: Page, label: string) => page.getByRole('link', { name: new RegExp(`^${label}: `) });

for (const scheme of ['light', 'dark'] as const) {
test(`Role dashboards: every number from its list's source, linked to it (${scheme})`, async ({ page }) => {
  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.waitForLoadState('networkidle');  // the admin dashboard's own requests to the same sources are done

  // each card's number as its list's source answered the page
  const [summary, jobsAnswer, updates] = await viewAs(page, 'Operator',
    ['/dashboard/summary', '/jobs?since_hours=24&limit=1', '/patches/fleet/summary']) as
    [Summary, { counts: { failed: number; running: number } }, { nodes: number; current: number }];
  const jobs = jobsAnswer.counts;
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

  const [auditorSummary, audit] = await viewAs(page, 'Auditor', ['/dashboard/summary', '/audit?limit=15']) as [Summary, { total: number }];
  await expect(card(page, 'Critical findings')).toHaveAttribute('href', '/vulnerabilities?tab=nodes&severity=critical');
  await expect(card(page, 'Critical findings')).toHaveAccessibleName(`Critical findings: ${auditorSummary.vulnerabilities.critical}`);
  await expect(card(page, 'Total findings')).toHaveAccessibleName(`Total findings: ${auditorSummary.vulnerabilities.total}`);
  await expect(card(page, 'Audit events')).toHaveAccessibleName(`Audit events: ${audit.total}`);
  await expect(card(page, 'Audit events')).toHaveAttribute('href', '/audit');

  const [viewerSummary] = await viewAs(page, 'Viewer', ['/dashboard/summary']) as [Summary];
  await expect(card(page, 'Total Nodes')).toHaveAccessibleName(`Total Nodes: ${viewerSummary.counts.total}`);
  await expect(card(page, 'Total Nodes')).toHaveAttribute('href', '/nodes');

  // a card opens its list
  await viewAs(page, 'Operator', []);
  await card(page, 'Running jobs').click();
  await expect(page).toHaveURL(/\/jobs\?status=running$/);
});
}
