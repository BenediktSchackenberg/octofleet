import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Auto-Fix jobs winget skipped: the Remediation page and the node page's Vulnerabilities tab say why - winget's
// catalog version (or the installed one) and the version the CVEs need - and "Fix source behind" from the third skip.
// The server's answers are given here (reason, versions and counts have unit and API tests). Light and dark. Invented
// names (pc-1, Example Browser).
const skipped = (id: number, nodeId: string, extra: object = {}) => ({
  id, vulnerability_id: id, remediation_package_id: 1, node_id: nodeId, software_name: 'Example Browser',
  software_version: '158.0.8127.109', cve_id: `CVE-2026-${2000 + id}`, cve_ids: [`CVE-2026-${2000 + id}`], status: 'skipped',
  requires_approval: false, created_at: new Date(Date.now() - id * 60_000).toISOString(), skip_reason: 'no_newer',
  catalog_version: '158.0.8127.108', needed_version: '159.0.8154.58', skip_count: 3, fix_source_behind: true, ...extra });

for (const scheme of ['light', 'dark'] as const) {
test(`Auto-Fix: why winget skipped a job (${scheme})`, async ({ page, request }) => {
  const hostname = `pc-1-${scheme}-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows 11 Pro' } } } })).ok()).toBeTruthy();
  const nodeId = (await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json()).id as string;
  const jobs = [skipped(1, nodeId), skipped(2, nodeId, { catalog_version: null, skip_count: 1, fix_source_behind: false }),
    skipped(3, nodeId, { software_name: 'Example Tool', software_version: '4.4.0', skip_reason: 'not_applicable',
      catalog_version: null, needed_version: null, skip_count: 1, fix_source_behind: false })];
  await page.route('**/api/v1/remediation/jobs?*', (route) => route.fulfill({ json: { jobs, cve_sources: {} } }));
  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));

  await page.goto('/remediation', { waitUntil: 'domcontentloaded' });
  const lines = page.getByTestId('autofix-skip');
  // one line per job, in the page's order (by the page's sort, not the answer's)
  await expect(lines).toHaveCount(3);
  const behind = lines.filter({ hasText: 'winget offers nothing newer than 158.0.8127.108' });
  await expect(behind).toContainText('winget offers nothing newer than 158.0.8127.108; the CVEs need 159.0.8154.58');
  await expect(behind.getByTestId('autofix-fix-source-behind')).toHaveText('Fix source behind - skipped 3 times');
  await expect(lines.filter({ hasText: 'the installed' }))
    .toHaveText('winget offers nothing newer than the installed 158.0.8127.109; the CVEs need 159.0.8154.58');
  await expect(lines.filter({ hasText: 'does not apply' })).toHaveText("winget's newer version does not apply to this system");
  await expect(page.getByTestId('autofix-fix-source-behind')).toHaveCount(1);
  await page.screenshot({ path: `screenshots/autofix-skipped-why-${scheme}.png` });

  // the node page: the newest skipped job per application and version
  await page.goto(`/nodes/${nodeId}?tab=vulnerabilities`, { waitUntil: 'domcontentloaded' });
  const box = page.getByTestId('node-autofix-skips');
  await expect(box).toContainText('Auto-Fix skipped');
  await expect(box.getByTestId('autofix-skip')).toHaveCount(2);
  await expect(box).toContainText('Example Browser 158.0.8127.109');
  await expect(box.getByTestId('autofix-fix-source-behind')).toHaveCount(1);
  await expect(box.getByRole('link', { name: 'Open Remediation' })).toHaveAttribute('href', '/remediation');
  await page.screenshot({ path: `screenshots/autofix-skipped-node-${scheme}.png` });
});
}
