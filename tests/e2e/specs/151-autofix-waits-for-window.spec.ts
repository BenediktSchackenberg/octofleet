import { test, expect } from '@playwright/test';

// Auto-Fix with "only in maintenance windows" and no window for the node: the job says it waits and why, with a link
// that opens the maintenance window form for that node; a job with a window only waits for the next one. The rule
// editor warns while the option is ticked and the rule's nodes have no window. The server's answers are given here
// (the job states and the rule check have API and unit tests). Light and dark. Invented names (pc-1).
const NODE = '6c1f2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b';
const job = (id: number, window_wait: string | null, extra: object = {}) => ({
  id, vulnerability_id: id, remediation_package_id: 1, node_id: NODE, software_name: 'Example Browser', software_version: '1.0',
  cve_id: `CVE-2026-${1000 + id}`, cve_ids: [`CVE-2026-${1000 + id}`], status: 'approved', requires_approval: false,
  created_at: new Date().toISOString(), maintenance_window_only: true, window_wait, ...extra });

for (const scheme of ['light', 'dark'] as const) {
test(`Auto-Fix: a job that waits for a maintenance window says why (${scheme})`, async ({ page }) => {
  await page.route('**/api/v1/remediation/jobs?*', (route) => route.fulfill({ json: {
    jobs: [job(1, 'no_window'), job(2, 'next_window'), job(3, null, { status: 'success', maintenance_window_only: false })],
    cve_sources: {} } }));
  await page.route('**/api/v1/remediation/rules/window-check?*', (route) => route.fulfill({ json: {
    matching_nodes: 2, without_window: 2, examples: ['pc-1', 'pc-2'] } }));
  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/remediation', { waitUntil: 'domcontentloaded' });

  const none = page.getByTestId('autofix-no-window');
  await expect(none).toHaveCount(1);
  await expect(none).toContainText('Waits for a maintenance window - none applies to this node - Add a maintenance window');
  await expect(none.getByRole('link', { name: 'Add a maintenance window' }))
    .toHaveAttribute('href', `/settings/maintenance-windows?new=1&target=node&id=${NODE}`);
  await expect(page.getByTestId('autofix-next-window')).toHaveText("Waits for the node's next maintenance window");
  await page.screenshot({ path: `screenshots/autofix-no-window-${scheme}.png` });

  // the rule editor with "Only during maintenance windows" (ticked by default)
  await page.getByRole('tab', { name: /Rules/ }).click();
  await page.getByRole('button', { name: 'Add rule' }).click();
  const warning = page.getByTestId('rule-no-window');
  await expect(warning).toContainText('No maintenance window applies to any of the 2 nodes this rule matches now');
  await expect(warning).toContainText('(pc-1, pc-2)');
  await page.screenshot({ path: `screenshots/autofix-rule-no-window-${scheme}.png` });
  await page.getByRole('checkbox', { name: 'Only during maintenance windows' }).click();
  await expect(warning).toHaveCount(0);
});
}
