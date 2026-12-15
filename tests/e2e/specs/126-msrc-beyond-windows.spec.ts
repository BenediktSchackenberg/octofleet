import { test, expect, type APIRequestContext } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Microsoft's data beyond Windows: an Exchange Server SE node's Vulnerabilities tab names the product, shows a
// CVE without a fix as "No fix yet" with a link to Microsoft's mitigation, and lists exploited CVEs first with
// an "Exploited" badge. A made-up MSRC document (1993-Dec) with two invented CVEs for Exchange Server SE RTM,
// imported during the test and emptied afterwards (CI runs with MSRC_SYNC=off). Its own document ID: spec 124 empties
// 1997-Nov and 1997-Dec when it ends, and with two workers that ran while this test looked for its rows.
const SE = '16792'; // MSRC: Microsoft Exchange Server Subscription Edition RTM
const FIXED = 'CVE-1997-99261';
const NO_FIX = 'CVE-1997-99262';

const vulnerability = (cve: string, title: string, exploited: boolean, fix: boolean) => ({
  CVE: cve, Title: { Value: title },
  ProductStatuses: [{ ProductID: [SE], Type: 3 }],
  Threats: [{ Type: 1, Description: { Value: `Publicly Disclosed:No;Exploited:${exploited ? 'Yes' : 'No'}` } },
            { Type: 3, Description: { Value: 'Important' }, ProductID: [SE] }],
  CVSSScoreSets: [{ BaseScore: exploited ? 8.1 : 7.5, ProductID: [SE] }],
  Remediations: fix ? [{ Description: { Value: '9972601' }, ProductID: [SE], Type: 2, SubType: 'Security Update', FixedBuild: '15.02.2562.099' }] : [],
  RevisionHistory: [{ Number: '1.0', Date: '1993-12-14T08:00:00Z' }],
});

const msrcDocument = (withCves: boolean) => ({
  DocumentTitle: { Value: '1993-Dec Security Updates' },
  DocumentTracking: { Identification: { ID: { Value: '1993-Dec' } }, InitialReleaseDate: '1993-12-14T08:00:00Z', CurrentReleaseDate: '1993-12-14T08:00:00Z' },
  ProductTree: { FullProductName: [{ ProductID: SE, Value: 'Microsoft Exchange Server Subscription Edition RTM' }] },
  Vulnerability: withCves ? [
    vulnerability(FIXED, 'Test Exchange Remote Code Execution Vulnerability', false, true),
    vulnerability(NO_FIX, 'Test Exchange Spoofing Vulnerability', true, false),
  ] : [],
});

async function headers() {
  return { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
}

async function msrc(request: APIRequestContext, withCves: boolean) {
  const r = await request.post(`${API_URL}/api/v1/vulnerabilities/msrc/documents`, { headers: await headers(), data: msrcDocument(withCves) });
  expect(r.ok(), await r.text()).toBeTruthy();
}

async function exchangeServer(request: APIRequestContext, name: string) {
  const common = { hostname: name, nodeId: name };
  const posts: [string, object][] = [
    ['system', { os: { name: 'Microsoft Windows Server 2025 Datacenter', version: '10.0', build: '26100.32522' } }],
    ['software', { programs: [
      { name: 'Microsoft Exchange Server Subscription Edition', version: '15.2.2562.57', publisher: 'Microsoft Corporation' },
      { name: 'Microsoft Exchange Server', version: '15.2.2562.17', publisher: 'Microsoft Corporation' },
    ] }],
  ];
  for (const [path, body] of posts) {
    const r = await request.post(`${API_URL}/api/v1/inventory/${path}`, { headers: await headers(), data: { ...common, ...body } });
    expect(r.ok(), await r.text()).toBeTruthy();
  }
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
});
test.afterAll(async ({ request }) => { await msrc(request, false); });

test('an Exchange node: product, no fix yet with mitigation, exploited first', async ({ page, request }) => {
  const name = `e2e-msrcx-${Date.now()}`;
  await exchangeServer(request, name);
  await msrc(request, true);

  await page.goto(`/nodes/${name}?tab=vulnerabilities&view=cves`, { waitUntil: 'domcontentloaded' });
  const rows = page.getByRole('row').filter({ hasText: /CVE-1997-9926/ });
  await expect(rows).toHaveCount(2, { timeout: 15_000 });

  // exploited first: badge, "No fix yet" and Microsoft's page for the mitigation, no KB
  const first = rows.nth(0);
  await expect(first).toContainText(NO_FIX);
  await expect(first.getByText('Exploited', { exact: true })).toBeVisible();
  await expect(first.getByText('No fix yet', { exact: true })).toBeVisible();
  await expect(first.getByRole('link', { name: 'Mitigation' })).toHaveAttribute(
    'href', `https://msrc.microsoft.com/update-guide/vulnerability/${NO_FIX}`);
  await expect(first).not.toContainText('KB9972601');

  // the fixed one: the KB as the fix, with the product named
  const second = rows.nth(1);
  await expect(second).toContainText(FIXED);
  await expect(second).toContainText('KB9972601');
  await expect(second).toContainText('Exchange Server SE');
  await expect(second).toContainText('15.2.2562.99');
  await expect(second.getByText('Exploited', { exact: true })).toHaveCount(0);

  // by update: the KB with its product, and the product's CVE without a fix
  await page.goto(`/nodes/${name}?tab=vulnerabilities`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('row').filter({ hasText: 'KB9972601' })).toContainText('Exchange Server SE', { timeout: 15_000 });
  await expect(page.getByRole('row').filter({ hasText: '15.2.2562.57' }).filter({ hasText: '1 exploited' })).toBeVisible();
});
