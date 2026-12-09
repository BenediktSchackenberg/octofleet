import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Jobs -> New job -> "Package from repository (Linux)": an action (Install / Update / Remove), package
// names checked as they are typed (a name that is not a plain package name keeps the button disabled),
// for Remove "Also remove packages that depend on them" (allowDependents, off by default). The job is
// sent as {"source": "repository", "packageNames": [...]} and its page shows the action and the names.
// The fixture creates what the page reads: a Linux node, by an inventory push.
test('Package from repository: action, names checked as typed, the job page shows them', async ({ page, request }) => {
  const hostname = `e2e-repo-pkg-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers, data: { hostname, nodeId: hostname, system: { os: { name: 'Rocky Linux 9.6 (Blue Onyx)' } } },
  })).ok()).toBeTruthy();

  await page.goto('/jobs', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/jobs?target=${hostname}`, { waitUntil: 'domcontentloaded' });
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByTestId('job-device')).toContainText(hostname);

  await dialog.getByLabel('Job type').selectOption('repository');
  await expect(dialog.getByText('Runs with the node\'s package manager (apt, dnf, yum or pacman) on Linux nodes.', { exact: false })).toBeVisible();
  const create = dialog.getByRole('button', { name: 'Create job' });
  const names = dialog.getByLabel('Packages', { exact: true });

  // nothing typed yet: nothing to create
  await expect(create).toBeDisabled();
  // a name that is not a plain package name: said at once, the button stays disabled
  await names.fill('tree htop;id');
  await expect(dialog.getByRole('alert')).toContainText('Not a plain package name: htop;id');
  await expect(names).toHaveAttribute('aria-invalid', 'true');
  await expect(create).toBeDisabled();

  // Remove: the checkbox for dependent packages, off by default, with its warning when on
  await dialog.getByLabel('Action', { exact: true }).selectOption('uninstall_package');
  const dependents = dialog.getByLabel('Also remove packages that depend on them');
  await expect(dependents).not.toBeChecked();
  await expect(dialog.getByText('Off: a removal that would take other packages with it fails and lists them.')).toBeVisible();
  await dependents.check();
  await expect(dialog.getByText('Packages that need these ones are removed too.', { exact: false })).toBeVisible();

  // valid names, separated by commas and spaces, each once
  await names.fill('tree, htop  tree');
  await expect(names).toHaveAttribute('aria-invalid', 'false');
  await expect(create).toBeEnabled();
  const posted = page.waitForRequest((r) => r.method() === 'POST' && new URL(r.url()).pathname === '/api/v1/jobs');
  await create.click();
  const body = (await posted).postDataJSON();
  expect(body.commandType).toBe('uninstall_package');
  expect(body.commandData).toEqual({ source: 'repository', packageNames: ['tree', 'htop'], allowDependents: true });

  // the job page: action, names and the dependents setting
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f-]{36}$/);
  await expect(page.getByText('Repository packages')).toBeVisible();
  await expect(page.getByTestId('job-package-names')).toHaveText('tree htop');
  await expect(page.getByText('Removed too')).toBeVisible();
  const jobId = page.url().split('/').pop();
  const job = await (await request.get(`${API_URL}/api/v1/jobs/${jobId}`, { headers })).json();
  expect(job.command_type).toBe('uninstall_package');
  expect(job.command_data.packageNames).toEqual(['tree', 'htop']);
});

test('Package from repository: Install sends no allowDependents, the library install says Windows', async ({ page, request }) => {
  const hostname = `e2e-repo-inst-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers, data: { hostname, nodeId: hostname, system: { os: { name: 'Debian GNU/Linux 12 (bookworm)' } } },
  })).ok()).toBeTruthy();

  await page.goto('/jobs', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/jobs?target=${hostname}`, { waitUntil: 'domcontentloaded' });
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByTestId('job-device')).toContainText(hostname);
  const jobType = dialog.getByLabel('Job type');
  await expect(jobType.locator('option[value="install_package"]')).toHaveText('Install from the software library (Windows)');

  await jobType.selectOption('repository');
  await expect(dialog.getByLabel('Also remove packages that depend on them')).toHaveCount(0);
  await dialog.getByLabel('Packages', { exact: true }).fill('tree');
  const posted = page.waitForRequest((r) => r.method() === 'POST' && new URL(r.url()).pathname === '/api/v1/jobs');
  await dialog.getByRole('button', { name: 'Create job' }).click();
  const body = (await posted).postDataJSON();
  expect(body.commandType).toBe('install_package');
  expect(body.commandData).toEqual({ source: 'repository', packageNames: ['tree'] });
  expect(body.name).toMatch(/^Install tree /);
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f-]{36}$/);
  await expect(page.getByTestId('job-package-names')).toHaveText('tree');
});
