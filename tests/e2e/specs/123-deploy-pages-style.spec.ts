import { test, expect, Page, APIRequestContext } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The Deploy area in the style guide (docs/UI-STYLE.md): Packages, a package, the repository, Deployments,
// a deployment and SQL Server. Per page: no emoji in the visible text, the page header and the shared table,
// and one function that still works. The data each page reads is created here.

// Pictographs and regional indicators (flags); arrows and check marks are not emoji
const EMOJI = /[\p{Extended_Pictographic}\u{1F1E6}-\u{1F1FF}]/u;

async function noEmoji(page: Page) {
  const text = await page.evaluate(() => document.body.innerText);
  expect(text.match(EMOJI)?.[0] ?? null).toBeNull();
}

/** the shared table (components/ui/table.tsx) */
const sharedTable = (page: Page) => page.locator('[data-slot="table"]').first();

async function json(request: APIRequestContext, method: 'post' | 'get', path: string, data?: unknown) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const res = await request[method](`${API_URL}/api/v1${path}`, { headers, data });
  expect(res.ok(), `${method} ${path}: ${res.status()}`).toBeTruthy();
  return res.json();
}

test.describe('deploy pages in the style guide', () => {
  const tag = `${Date.now()}`;
  let pkg: { id: string };
  let version: { id: string };
  let deployment: { id: string };
  let nodeId: string;
  let fileId: string;
  let profileId: string;
  let groupId: string;
  let assignmentId: string | undefined;
  let groupDeploymentId: string | undefined;
  let nodeDeploymentId: string | undefined;
  const host = `e2e-deploy-style-${tag}`;
  const pkgName = `E2E style package ${tag}`;
  const fileName = `e2e-style-${tag}.txt`;

  test.beforeAll(async ({ request }) => {
    pkg = await json(request, 'post', '/packages', { name: `e2e-style-${tag}`, displayName: pkgName, vendor: 'E2E vendor', category: 'utility' });
    version = await json(request, 'post', `/packages/${pkg.id}/versions`, { version: '1.0', filename: `e2e-style-${tag}.msi` });
    // an inventory-pushed node as the deployment's target
    await json(request, 'post', '/inventory/full', { hostname: host, nodeId: host, system: { os: { name: 'Microsoft Windows Server 2025 Standard' } } });
    nodeId = (await json(request, 'get', `/nodes/${host}`)).id;
    deployment = await json(request, 'post', '/deployments', {
      name: `E2E style deployment ${tag}`, packageVersionId: version.id, targetType: 'node', targetId: nodeId, status: 'paused',
    });
    const upload = await request.post(`${API_URL}/api/v1/repo/upload`, {
      headers: await getAuthHeaders(),
      multipart: { file: { name: fileName, mimeType: 'text/plain', buffer: Buffer.from(`deploy pages ${tag}\n`) }, display_name: `E2E style file ${tag}` },
    });
    expect(upload.ok()).toBeTruthy();
    fileId = (await upload.json()).id;
    // a SQL Server profile: a stored setting, nothing is installed with it
    profileId = (await json(request, 'post', '/mssql/configs', { name: `E2E style profile ${tag}`, edition: 'developer', version: '2022', port: 1433,
      diskConfigs: [{ purpose: 'data', diskNumber: 1, driveLetter: 'D', folder: 'Data' }],
    })).id;
    groupId = (await json(request, 'post', '/groups', { name: `E2E style group ${tag}` })).group.id;
  });

  test.afterAll(async ({ request }) => {
    const headers = await getAuthHeaders();
    if (deployment) await request.delete(`${API_URL}/api/v1/deployments/${deployment.id}`, { headers });
    if (groupDeploymentId) await request.delete(`${API_URL}/api/v1/deployments/${groupDeploymentId}`, { headers });
    if (nodeDeploymentId) await request.delete(`${API_URL}/api/v1/deployments/${nodeDeploymentId}`, { headers });
    if (pkg) await request.delete(`${API_URL}/api/v1/packages/${pkg.id}`, { headers });
    if (fileId) await request.delete(`${API_URL}/api/v1/repo/files/${fileId}`, { headers });
    if (assignmentId) await request.delete(`${API_URL}/api/v1/mssql/assignments/${assignmentId}`, { headers });
    if (profileId) await request.delete(`${API_URL}/api/v1/mssql/configs/${profileId}`, { headers });
    if (groupId) await request.delete(`${API_URL}/api/v1/groups/${groupId}`, { headers });
  });

  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  });

  test('packages: header, the shared table, search in the filter row', async ({ page }) => {
    await page.goto('/packages', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { level: 1, name: 'Packages', exact: true })).toBeVisible();
    await expect(page.getByRole('link', { name: pkgName })).toBeVisible();
    await expect(sharedTable(page)).toBeVisible();
    // the categories are a filter in the row, not a box beside the list
    await expect(page.getByLabel('Categories')).toBeVisible();
    await noEmoji(page);
    // function: the search finds the package; a search without match is one line
    await page.getByTestId('packages-search').fill(tag);
    await expect(page.getByRole('link', { name: pkgName })).toBeVisible();
    await page.getByTestId('packages-search').fill(`no-such-package-${tag}`);
    await expect(page.getByTestId('packages-empty')).toBeVisible();
  });

  test('package: back link, header, versions in the shared table, edit', async ({ page }) => {
    await page.goto(`/packages/${pkg.id}`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { level: 1, name: pkgName })).toBeVisible();
    await expect(page.locator('main').getByRole('link', { name: 'Packages', exact: true })).toHaveAttribute('href', '/packages');
    await expect(sharedTable(page)).toBeVisible();
    // a version opens in place with its configuration and detection rules
    await page.getByText(`e2e-style-${tag}.msi`).click();
    await expect(page.getByText('Detection rules')).toBeVisible();
    await noEmoji(page);
    // function: edit the package
    await page.getByRole('button', { name: 'Edit', exact: true }).first().click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Vendor').fill(`E2E vendor ${tag}`);
    await dialog.getByRole('button', { name: 'Save' }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.getByText(`E2E vendor ${tag}`)).toBeVisible();
  });

  test('repository: header, the shared table, the cache dialog opens and cancels', async ({ page }) => {
    await page.goto('/repo', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { level: 1, name: 'Software repository' })).toBeVisible();
    await expect(page.getByText(`E2E style file ${tag}`)).toBeVisible();
    await expect(sharedTable(page)).toBeVisible();
    await noEmoji(page);
    // the file downloads from its link
    const href = await page.getByRole('row', { name: new RegExp(`E2E style file ${tag}`) }).getByRole('link', { name: 'Download' }).getAttribute('href');
    expect(href).toMatch(new RegExp(`/api/v1/repo/download/${fileId}$`));
    const download = await page.request.get(href!);
    expect(await download.text()).toBe(`deploy pages ${tag}\n`);
    // function: the cache dialog opens and is cancelled
    await page.getByRole('button', { name: 'Cache URL' }).click();
    await expect(page.getByRole('dialog')).toBeVisible();
    await page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
  });

  test('deployments: header, state tabs with counts, the shared table, the Soon tiles', async ({ page }) => {
    await page.goto('/deployments', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { level: 1, name: 'Deployments', exact: true })).toBeVisible();
    await expect(page.getByRole('link', { name: `E2E style deployment ${tag}` })).toBeVisible();
    await expect(sharedTable(page)).toBeVisible();
    // the two planned deployments stay visible, marked as coming
    for (const id of ['special-smart-install', 'special-custom-scripts']) {
      await expect(page.getByTestId(id)).toBeVisible();
      await expect(page.getByTestId(id)).toContainText('Soon');
    }
    await expect(page.getByTestId('special-mssql')).toHaveAttribute('href', '/deployments/mssql');
    await noEmoji(page);
    // function: the state tab filters the list and keeps the state in the URL
    await page.getByRole('tab', { name: /^Paused \d+$/ }).click();
    await expect(page).toHaveURL(/status=paused/);
    await expect(page.getByRole('link', { name: `E2E style deployment ${tag}` })).toBeVisible();
    await page.getByRole('tab', { name: /^Completed \d+$/ }).click();
    await expect(page.getByRole('link', { name: `E2E style deployment ${tag}` })).toHaveCount(0);
  });

  test('deployment: back link, header with the state, the node in the shared table', async ({ page }) => {
    await page.goto(`/deployments/${deployment.id}`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { level: 1, name: `E2E style deployment ${tag}` })).toBeVisible();
    await expect(page.locator('main').getByRole('link', { name: 'Deployments', exact: true })).toHaveAttribute('href', '/deployments');
    await expect(page.getByTestId('deployment-state')).toHaveText('Paused');
    await expect(sharedTable(page)).toBeVisible();
    await noEmoji(page);
    // function: the target node is listed and links to its page
    await expect(page.getByRole('link', { name: host })).toHaveAttribute('href', `/nodes/${nodeId}`);
  });

  test('new deployment: a group target can be selected and created', async ({ page, request }) => {
    await page.goto('/deployments', { waitUntil: 'domcontentloaded' });
    await page.getByRole('button', { name: 'New deployment' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByRole('combobox').nth(1).click();
    await page.getByRole('option', { name: 'Group', exact: true }).click();
    // the group is a search picker (hundreds of groups): type to narrow, then choose
    await dialog.getByPlaceholder('Search groups').fill(`E2E style group ${tag}`);
    await expect(dialog.getByRole('option', { name: `E2E style group ${tag}` })).toBeVisible();
    await dialog.getByRole('option', { name: `E2E style group ${tag}` }).click();
    await expect(dialog).toContainText(`E2E style group ${tag}`);
    await dialog.getByRole('textbox', { name: 'Name' }).fill(`E2E group deployment ${tag}`);
    await dialog.getByRole('combobox').first().click();
    await page.getByRole('option', { name: new RegExp(`E2E style package ${tag}`) }).click();
    await dialog.getByRole('button', { name: 'Create deployment' }).click();
    await expect(dialog).toHaveCount(0);
    const deployments = await json(request, 'get', '/deployments');
    const created = deployments.find((d: { name: string }) => d.name === `E2E group deployment ${tag}`);
    expect(created).toBeTruthy();
    expect(created.target_type).toBe('group');
    expect(created.target_id).toBe(groupId);
    groupDeploymentId = created.id;
  });

  test('new deployment: a single node is found by search, not loaded with the whole fleet', async ({ page, request }) => {
    // the dialog asks /nodes/pick (20 by name, then what is typed) - never /nodes, the whole fleet with its summaries
    await page.goto('/deployments', { waitUntil: 'domcontentloaded' });
    const fleetLoads: string[] = [];
    page.on('request', (r) => { if (/\/api\/v1\/nodes(\?|$)/.test(r.url())) fleetLoads.push(r.url()); });
    await page.getByRole('button', { name: 'New deployment' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByRole('combobox').nth(1).click();
    await page.getByRole('option', { name: 'Single node', exact: true }).click();
    const picker = dialog.getByPlaceholder('Search by name or node ID');
    // part of the hostname is enough; the server filters
    await picker.fill(`deploy-style-${tag}`);
    await expect(dialog.getByRole('option', { name: new RegExp(host) })).toBeVisible();
    await dialog.getByRole('option', { name: new RegExp(host) }).click();
    await expect(dialog).toContainText(host);
    await dialog.getByRole('textbox', { name: 'Name' }).fill(`E2E node deployment ${tag}`);
    await dialog.getByRole('combobox').first().click();
    await page.getByRole('option', { name: new RegExp(`E2E style package ${tag}`) }).click();
    await dialog.getByRole('button', { name: 'Create deployment' }).click();
    await expect(dialog).toHaveCount(0);
    const deployments = await json(request, 'get', '/deployments');
    const created = deployments.find((d: { name: string }) => d.name === `E2E node deployment ${tag}`);
    expect(created).toBeTruthy();
    expect(created.target_type).toBe('node');
    expect(created.target_id).toBe(nodeId);
    nodeDeploymentId = created.id;
    expect(fleetLoads).toEqual([]);
  });

  test('SQL Server: back link, header, profile tabs with counts, the profile form', async ({ page }) => {
    await page.goto('/deployments/mssql', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { level: 1, name: 'SQL Server deployments' })).toBeVisible();
    await expect(page.locator('main').getByRole('link', { name: 'Deployments', exact: true })).toHaveAttribute('href', '/deployments');
    await page.getByRole('tab', { name: /Profiles \d+/ }).click();
    await expect(page).toHaveURL(/tab=configs/);
    await expect(page.getByRole('cell', { name: `E2E style profile ${tag}` })).toBeVisible();
    await expect(sharedTable(page)).toBeVisible();
    await noEmoji(page);
    // function: the profile form shows its fields with their help and is cancelled (nothing is created)
    await page.getByRole('button', { name: 'New profile' }).click();
    const form = page.getByTestId('mssql-profile-form');
    await expect(form.getByLabel('Name')).toBeVisible();
    await expect(form.getByText('1433 for the default instance.')).toBeVisible();
    await form.getByRole('button', { name: 'Cancel' }).click();
    await expect(form).toHaveCount(0);
    await page.getByRole('tab', { name: /Assignments \d+/ }).click();
    await expect(page.getByRole('button', { name: 'New assignment' })).toBeVisible();
  });

  test('SQL Server: disks render and an assignment can be created without exposing its password', async ({ page, request }) => {
    await page.goto('/deployments/mssql?tab=configs', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('row', { name: new RegExp(`E2E style profile ${tag}`) })).toContainText('D:\\Data');
    await page.getByRole('tab', { name: /Assignments \d+/ }).click();
    await page.getByRole('button', { name: 'New assignment' }).click();
    const form = page.getByTestId('mssql-assignment-form');
    await form.getByRole('combobox', { name: 'Profile' }).click();
    await page.getByRole('option', { name: new RegExp(`E2E style profile ${tag}`) }).click();
    await form.getByRole('combobox', { name: 'Group' }).fill(`E2E style group ${tag}`);
    // the option carries the group's server count as its hint
    await form.getByRole('option', { name: new RegExp(`E2E style group ${tag}.*servers?`) }).click();
    const password = `E2E-only-${tag}!`;
    await form.locator('input[type="password"]').fill(password);
    await form.getByRole('button', { name: 'Assign' }).click();
    await expect(form).toHaveCount(0);
    await expect(page.getByRole('row', { name: new RegExp(`E2E style profile ${tag}`) })).toContainText(`E2E style group ${tag}`);
    const assignments = await json(request, 'get', '/mssql/assignments');
    assignmentId = assignments.assignments.find((a: { configId: string; groupId: string }) => a.configId === profileId && a.groupId === groupId)?.id;
    expect(assignmentId).toBeTruthy();
    expect(JSON.stringify(assignments)).not.toContain(password);
  });
});
