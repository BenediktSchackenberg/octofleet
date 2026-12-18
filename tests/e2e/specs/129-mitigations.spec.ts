import { test, expect, type APIRequestContext } from '@playwright/test';
import { API_URL, getAuthHeaders, answerConfirm } from './helpers';

// Mitigations (Settings -> Mitigations): Microsoft's Exchange EM table imported from a saved page, an admin defines a
// rewrite-rule check in the form, and the Exchange node whose rule does what the check says lists the CVE under
// "Mitigated (1)" instead of open; deleted, the CVE is open again. Data: a made-up MSRC document (1994-Nov) with one
// invented Exchange CVE without a fix, and a node whose agent reports an OWA rule under a name of its own.
const SE = '16792'; // MSRC: Microsoft Exchange Server Subscription Edition RTM
const NO_FIX = 'CVE-1994-99291';
const RUN = Date.now().toString(36);
const node = `e2e-mitig-exchange-${RUN}`;
const TITLE = `OWA CSP rule ${RUN}`;
const RULE = 'E2E OWA CSP - outbound';
const OWA_PAGES = '^/owa/?($|\\?|default\\.aspx)';

const msrcDocument = (withCves: boolean) => ({
  DocumentTitle: { Value: '1994-Nov Security Updates' },
  DocumentTracking: { Identification: { ID: { Value: '1994-Nov' } }, InitialReleaseDate: '1994-11-08T08:00:00Z', CurrentReleaseDate: '1994-11-08T08:00:00Z' },
  ProductTree: { FullProductName: [{ ProductID: SE, Value: 'Microsoft Exchange Server Subscription Edition RTM' }] },
  Vulnerability: withCves ? [{
    CVE: NO_FIX, Title: { Value: 'Test Exchange Spoofing Vulnerability' },
    ProductStatuses: [{ ProductID: [SE], Type: 3 }],
    Threats: [{ Type: 3, Description: { Value: 'Important' }, ProductID: [SE] }],
    CVSSScoreSets: [{ BaseScore: 8.1, ProductID: [SE] }],
    Remediations: [{ Description: { Value: 'Apply the emergency mitigation.' }, ProductID: [SE], Type: 1 }],
    RevisionHistory: [{ Number: '1.0', Date: '1994-11-08T08:00:00Z' }],
  }] : [],
});

// Microsoft's EM table as its page has it (the mitigation rows; the backend reads the table whose header names "Mitigation ID")
const EM_PAGE = `<html><body><table><thead><tr><th>Serial number</th><th>Mitigation ID</th><th>Description</th>
<th>Lowest version applicable</th><th>Highest version applicable</th><th>Rollback procedure</th></tr></thead><tbody>
<tr><td>1</td><td>PING1</td><td>EEMS heartbeat probe.</td><td>- Exchange SE: RTM</td><td>N/A</td><td>No rollback required.</td></tr>
<tr><td>3</td><td>M2</td><td>Mitigation of CVE-2026-42897 and CVE-2026-145693 via a URL Rewrite configuration.</td>
<td>- Exchange SE: RTM</td><td>- Exchange SE: June 2026 SU</td><td>See M2 rollback procedure.</td></tr></tbody></table></body></html>`;

async function headers() {
  return { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
}

async function api(request: APIRequestContext, method: 'get' | 'post' | 'delete', path: string, data?: object) {
  const r = await request[method](`${API_URL}/api/v1${path}`, { headers: await headers(), data });
  expect(r.ok(), `${path}: ${await r.text()}`).toBeTruthy();
  return r.json();
}

test.describe.configure({ mode: 'serial' });
// each test waits for the background evaluation of the fleet (up to 30 s per change)
test.setTimeout(180_000);

test.beforeAll(async ({ request }) => {
  await api(request, 'post', '/vulnerabilities/msrc/documents', msrcDocument(true));
  const r = await request.post(`${API_URL}/api/v1/vulnerabilities/mitigations/microsoft/import`, {
    headers: { ...(await getAuthHeaders()), 'Content-Type': 'text/html' }, data: EM_PAGE });
  expect(r.ok(), await r.text()).toBeTruthy();
  // the node as its agent reports it: Exchange SE, and the outbound rule on /owa under a name of its own
  await api(request, 'post', '/inventory/system', { hostname: node, nodeId: node, os: { name: 'Microsoft Windows Server 2025 Datacenter', version: '10.0', build: '26100.32522' } });
  await api(request, 'post', '/inventory/software', {
    hostname: node, nodeId: node,
    programs: [{ name: 'Microsoft Exchange Server Subscription Edition', version: '15.2.2562.58', publisher: 'Microsoft Corporation' }],
    exchange: {
      build: '15.2.2562.58', mitigationService: 'Running',
      rewrite: [{ path: '/owa', inbound: [], outbound: [{
        name: RULE, enabled: true, serverVariable: 'RESPONSE_Content_Security_Policy', actionType: 'Rewrite',
        actionValue: "{R:1}; script-src-attr 'none'", preCondition: 'E2E OWA pages', conditions: [] }],
      preConditions: [{ name: 'E2E OWA pages', conditions: [
        { input: '{RESPONSE_CONTENT_TYPE}', pattern: '^text/html' }, { input: '{REQUEST_URI}', pattern: OWA_PAGES }] }] }],
    },
  });
});

test.afterAll(async ({ request }) => {
  const list = await api(request, 'get', '/vulnerabilities/mitigations');
  for (const d of list.definitions as { id: number; title: string }[])
    if (d.title === TITLE) await api(request, 'delete', `/vulnerabilities/mitigations/${d.id}`);
  await api(request, 'post', '/vulnerabilities/msrc/documents', msrcDocument(false));
});

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
});

test('an admin defines a rewrite-rule check: the node lists the CVE as mitigated, deleted it is open again', async ({ page }) => {
  // before: the CVE is open on the node
  await page.goto(`/nodes/${node}?tab=vulnerabilities&view=cves`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('row').filter({ hasText: NO_FIX })).toHaveCount(1, { timeout: 15_000 });
  await expect(page.getByRole('heading', { name: /^Mitigated/ })).toHaveCount(0);

  // Settings -> Mitigations: Microsoft's M2 from the imported table, read-only apart from on/off
  await page.goto('/settings/mitigations', { waitUntil: 'domcontentloaded' });
  const m2 = page.getByRole('row').filter({ hasText: 'Exchange EM M2' });
  await expect(m2).toContainText('CVE-2026-145693, CVE-2026-42897', { timeout: 15_000 });
  await expect(m2).toContainText('Microsoft (Exchange Emergency Mitigation)');
  await expect(m2.getByRole('button', { name: /^Delete/ })).toHaveCount(0);
  await expect(page.getByTestId('em-sync-state')).toContainText("Microsoft's table read at");

  // a new check in the form
  await page.getByRole('button', { name: 'New mitigation' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Title').fill(TITLE);
  await dialog.getByLabel('CVEs (comma separated)').fill(NO_FIX);
  await expect(dialog.getByLabel('Check')).toHaveValue('iis_rewrite_rule');
  await expect(dialog.getByLabel('Application path')).toHaveValue('/owa');
  await dialog.getByLabel('Server variable').fill('RESPONSE_Content_Security_Policy');
  await dialog.getByLabel('Action type').fill('Rewrite');
  await dialog.getByLabel('Action value').fill("{R:1}; script-src-attr 'none'");
  await dialog.getByLabel('Conditions').fill(`{RESPONSE_CONTENT_TYPE} ^text/html\n{REQUEST_URI} ${OWA_PAGES}`);
  await dialog.getByRole('button', { name: 'Create' }).click();
  await expect(dialog).toHaveCount(0);
  const own = page.getByRole('row').filter({ hasText: TITLE });
  await expect(own).toContainText(NO_FIX);
  await expect(own).toContainText('URL Rewrite rule (outbound) on /owa');
  // the fleet is evaluated in the background: the row counts the node (and those of earlier runs on a reused stack)
  await expect.poll(async () => {
    await page.reload({ waitUntil: 'domcontentloaded' });
    return Number((await own.getByRole('cell').nth(3).textContent())?.trim());
  }, { timeout: 30_000 }).toBeGreaterThanOrEqual(1);

  // the node: mitigated, with the rule that showed it, not among the open CVEs
  await page.goto(`/nodes/${node}?tab=vulnerabilities&view=cves`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Mitigated (1)' })).toBeVisible({ timeout: 15_000 });
  const mitigated = page.getByRole('row').filter({ hasText: NO_FIX });
  await expect(mitigated).toHaveCount(1);
  await expect(mitigated).toContainText(TITLE);
  await expect(mitigated).toContainText(`Rule "${RULE}" on /owa`);

  // deleted: open again
  await page.goto('/settings/mitigations', { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: `Delete ${TITLE}` }).click();
  await answerConfirm(page, 'mitigation-delete-confirm', true, `Delete the mitigation "${TITLE}"?`);
  await expect(page.getByRole('row').filter({ hasText: TITLE })).toHaveCount(0);
  await expect.poll(async () => {
    await page.goto(`/nodes/${node}?tab=vulnerabilities&view=cves`, { waitUntil: 'domcontentloaded' });
    await page.getByRole('row').filter({ hasText: NO_FIX }).first().waitFor({ timeout: 15_000 });
    return page.getByRole('heading', { name: /^Mitigated/ }).count();
  }, { timeout: 30_000 }).toBe(0);
});

for (const scheme of ['light', 'dark'] as const) {
  test(`screenshots ${scheme}: the settings page, the form and the node's mitigated list`, async ({ page, request }) => {
    const created = await api(request, 'post', '/vulnerabilities/mitigations', {
      title: TITLE, cves: [NO_FIX], note: 'EOMT applied the rule on this server',
      check: { kind: 'iis_rewrite_rule', path: '/owa', direction: 'outbound',
        fields: { serverVariable: 'RESPONSE_Content_Security_Policy', actionType: 'Rewrite', actionValue: "{R:1}; script-src-attr 'none'" },
        conditions: [{ input: '{RESPONSE_CONTENT_TYPE}', pattern: '^text/html' }, { input: '{REQUEST_URI}', pattern: OWA_PAGES }] } });
    try {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width: 1280, height: 1000 });  // the Mitigated list below the open findings
      await page.goto(`/nodes/${node}?tab=vulnerabilities&view=cves`, { waitUntil: 'domcontentloaded' });
      await expect.poll(async () => {
        await page.reload({ waitUntil: 'domcontentloaded' });
        return page.getByRole('heading', { name: 'Mitigated (1)' }).waitFor({ timeout: 10_000 }).then(() => true, () => false);
      }, { timeout: 30_000 }).toBe(true);
      await page.getByRole('heading', { name: 'Mitigated (1)' }).scrollIntoViewIfNeeded();
      await page.screenshot({ path: `screenshots/mitigations-node-${scheme}.png` });
      await page.goto('/settings/mitigations', { waitUntil: 'domcontentloaded' });
      await expect(page.getByRole('row').filter({ hasText: TITLE })).toBeVisible({ timeout: 15_000 });
      await page.screenshot({ path: `screenshots/mitigations-settings-${scheme}.png`, fullPage: true });
      await page.getByRole('button', { name: `Edit ${TITLE}` }).click();
      await expect(page.getByRole('dialog')).toBeVisible();
      // after the opening animation
      await page.getByRole('dialog').evaluate((el) => Promise.all(el.getAnimations({ subtree: true }).map((a) => a.finished)));
      await page.screenshot({ path: `screenshots/mitigations-form-${scheme}.png` });
    } finally {
      await api(request, 'delete', `/vulnerabilities/mitigations/${created.id}`);
    }
  });
}
