import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The Jobs list and the job page in the style of the node page: states as coloured text, the node's own
// result in the node view, the job page with its details, its runs by state, the reason of a failed run
// under its row, its output on click, and "Retry failed".
test('Jobs: node view with the node\'s own result; job page with runs by state and Retry failed', async ({ page, request }) => {
  const hostname = `e2e-jobpage-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers, data: { hostname, nodeId: hostname, system: { os: { name: 'Ubuntu 26.04 LTS' } } },
  })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();
  const name = `E2E job page ${Date.now()}`;
  const created = await (await request.post(`${API_URL}/api/v1/jobs`, {
    headers, data: { name, targetType: 'device', targetId: node.id, commandType: 'run', commandData: { command: ['df', '-h'] } },
  })).json();
  const detail = await (await request.get(`${API_URL}/api/v1/jobs/${created.id}`, { headers })).json();
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${detail.instances[0].id}/result`, {
    headers, data: { success: false, status: 'failed', exitCode: 2, stdout: 'Filesystem Size', stderr: 'df: /mnt: No such file' },
  })).ok()).toBeTruthy();

  // the node view: the state and result are this node's
  await page.goto(`/jobs?node=${hostname}`, { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('columnheader', { name: 'State here' })).toBeVisible();
  const row = page.locator('tbody tr', { hasText: name });
  await expect(row).toContainText('Failed');
  await expect(row).toContainText('Command');            // the type in words
  await expect(row).toContainText('df: /mnt: No such file');
  await expect(page.getByRole('tab', { name: /^Failed/ })).toHaveText('Failed 1');

  // a row opens the job page
  await row.click();
  await expect(page).toHaveURL(new RegExp(`/jobs/${created.id}$`));
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(name);
  await expect(page.getByRole('link', { name: 'Jobs' }).first()).toHaveAttribute('href', '/jobs');
  await expect(page.getByText('df -h', { exact: true })).toBeVisible();   // the command, readable
  await expect(page.getByRole('heading', { name: 'Runs (1)' })).toBeVisible();
  await expect(page.getByRole('tab', { name: /^Failed/ })).toHaveText('Failed 1');
  const run = page.locator('tbody tr', { has: page.getByRole('link', { name: hostname }) });
  await expect(run).toContainText('Failed');
  await expect(page.locator('tbody pre').first()).toContainText('df: /mnt: No such file'); // why, under the row

  // the output opens on click
  await run.click();
  await expect(page.getByText('Filesystem Size')).toBeVisible();

  // Retry failed: the run is pending again, the button goes
  await page.getByRole('button', { name: 'Retry all failed (1)' }).click();
  await expect(run).toContainText('Pending');
  await expect(page.getByRole('button', { name: /Retry all failed/ })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Cancel job' })).toBeVisible();

  // no emojis on the page
  const text = await page.getByRole('main').innerText();
  expect(text).not.toMatch(/\p{Extended_Pictographic}/u);
});

// A job for all devices: a warning with the number of nodes, created only after it is confirmed
test('New job: all devices only with a warning and a confirmation', async ({ page }) => {
  await page.goto('/jobs', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'New job' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByLabel('Target')).toHaveValue('device');   // not all devices by default
  await expect(dialog.getByRole('alert')).toHaveCount(0);
  await dialog.getByLabel('Command').fill('hostname');
  await dialog.getByLabel('Target').selectOption('all');
  await expect(dialog.getByRole('alert')).toContainText(/runs on all \d+ nodes at once/);
  const create = dialog.getByRole('button', { name: 'Create job' });
  await expect(create).toBeDisabled();
  await dialog.getByRole('checkbox', { name: /Run it on all \d+ nodes/ }).check();
  await expect(create).toBeEnabled();
  // switching the target away and back asks again
  await dialog.getByLabel('Target').selectOption('group');
  await dialog.getByLabel('Target').selectOption('all');
  await expect(create).toBeDisabled();
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(dialog).toHaveCount(0);
});

// New job: a node is found by search on the server (no list of every node); nothing chosen, no job
test('New job: the device is searched on the server', async ({ page, request }) => {
  const tag = `e2epick${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  for (const name of [`${tag}-web-1`, `${tag}-web-2`, `${tag}-db-1`]) {
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname: name, nodeId: name, hardware: { cpu: { name: 'Test CPU', cores: 2 } } } })).ok()).toBeTruthy();
  }
  await page.goto('/jobs', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'New job' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Command').fill('hostname');
  const create = dialog.getByRole('button', { name: 'Create job' });
  await expect(create).toBeDisabled();                     // no device chosen yet
  const search = dialog.getByRole('combobox', { name: 'Device' });
  const asked = page.waitForRequest((r) => r.url().includes('/nodes/pick') && r.url().includes(`${tag}%20web`));
  await search.fill(`${tag} web`);
  await asked;
  const options = dialog.getByRole('listbox', { name: 'Device' }).getByRole('option');   // not the selects' options
  await expect(options).toHaveCount(2);
  await expect(options.first()).toContainText(`${tag}-web-1`);
  await options.nth(1).click();
  await expect(dialog.getByTestId('job-device')).toContainText(`${tag}-web-2`);
  await expect(create).toBeEnabled();
  await dialog.getByRole('button', { name: 'Cancel' }).click();
});

// New job: Restart the agent needs no command; the job is a restart-agent job for the chosen node
test('New job: restart the agent on a node', async ({ page, request }) => {
  const name = `e2erst${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: name, nodeId: name, hardware: { cpu: { name: 'Test CPU', cores: 2 } } } })).ok()).toBeTruthy();
  await page.goto('/jobs', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'New job' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Job type').selectOption('restart-agent');
  await expect(dialog.getByLabel('Command')).toHaveCount(0);
  await expect(dialog.getByTestId('job-restart-help')).toContainText('not the node itself');
  const create = dialog.getByRole('button', { name: 'Create job' });
  await expect(create).toBeDisabled();                     // no device chosen yet
  await dialog.getByRole('combobox', { name: 'Device' }).fill(name);
  const option = dialog.getByRole('listbox', { name: 'Device' }).getByRole('option');
  await expect(option).toHaveCount(1);
  await option.click();
  const created = page.waitForResponse((r) => r.url().endsWith('/api/v1/jobs') && r.request().method() === 'POST');
  await create.click();
  const res = await created;
  expect(res.status()).toBe(200);
  const sent = res.request().postDataJSON();
  expect(sent.commandType).toBe('restart-agent');
  expect(sent.name).toMatch(/^Restart the agent /);
  const job = await (await request.get(`${API_URL}/api/v1/jobs/${(await res.json()).id}`, { headers })).json();
  expect(job.command_type).toBe('restart-agent');
});
