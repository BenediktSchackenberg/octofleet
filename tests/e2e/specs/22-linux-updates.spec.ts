import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Linux nodes: the Updates tab shows the last update search (a patch_scan job's result), a reboot
// flag, and starts a patch_scan job; "Install updates" asks first, for all updates or only the selected
// packages - and names what the Linux approval rules do not approve.
test('Linux updates: last search, reboot flag, search and install with confirmation', async ({ page, request }) => {
  const hostname = `e2e-linux-upd-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const pushed = await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers,
    data: {
      hostname, nodeId: hostname,
      system: { os: { name: 'Ubuntu 26.04 LTS' } },
      updates: {
        packageManager: 'apt', totalUpdates: 2, securityUpdates: 1, rebootRequired: true,
        rebootPackages: ['linux-image-7.0.0-44-generic'],
        scan: { status: 'partial', source: 'apt', error: 'W: Failed to fetch http://mirror.example/repo', duration_seconds: 4 },
        updates: [
          { name: 'openssl', newVersion: '3.5.1-1ubuntu2.1', repository: 'resolute-security', security: true },
          { name: 'systemd', newVersion: '259.2-1ubuntu3.1', repository: 'resolute-updates', security: false },
        ],
      },
    },
  });
  expect(pushed.ok()).toBeTruthy();

  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.reload({ waitUntil: 'domcontentloaded' });

  await expect(page.getByText('Last search by Octofleet:')).toBeVisible();
  await expect(page.getByText('With errors')).toBeVisible();
  await expect(page.getByText('via apt')).toBeVisible();
  await expect(page.getByText('Package updates (2)')).toBeVisible();
  await expect(page.getByText('Reboot required')).toBeVisible();
  // The Updates tab is highlighted while updates are pending
  const tab = page.getByRole('tab', { name: /Updates/ });
  await expect(tab).toHaveAttribute('title', 'Pending updates: 2');
  await expect(page.getByText('Pending updates: 2')).toBeVisible();
  await expect(tab).toHaveClass(/text-amber-500/);

  // Install asks first; cancelling creates no job
  await page.getByRole('button', { name: /Install updates/ }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByText('Install all updates?')).toBeVisible();
  // the reboot choice, like on Windows: no reboot by default
  await expect(dialog.getByLabel(/^Don't reboot/)).toBeChecked();
  // openssl and systemd may need a reboot (estimated from the names); one is already pending
  await expect(dialog).toContainText('A reboot is already pending on this node.');
  await expect(dialog).toContainText('may need a reboot');
  await expect(dialog).toContainText('estimated from the package names');
  await expect(dialog).toContainText('all 2 package updates with apt');
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(dialog).toBeHidden();

  // Selecting packages: the dialog asks for those only. No Linux approval rule approves them, so it
  // names them; the admin may approve them for this node (spec 68 follows that through) - cancelled
  // here, so no job is created
  await page.getByRole('checkbox', { name: 'Select openssl' }).check();
  await page.getByRole('button', { name: /Install selected \(1\)/ }).click();
  // one package selected: singular title and text
  await expect(dialog.getByText('Install the selected update?')).toBeVisible();
  await expect(dialog).toContainText('this package with apt: openssl');
  await expect(dialog).toContainText('Not approved yet (1): openssl');
  await expect(dialog.getByRole('button', { name: 'Approve for this node and install' })).toBeVisible();
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(dialog).toBeHidden();
  await page.reload({ waitUntil: 'domcontentloaded' });

  // Search: a patch_scan job for the node; no agent answers in the test, so the button waits
  await page.getByRole('button', { name: /Search for updates/ }).click();
  await expect(page.getByRole('button', { name: /Searching/ })).toBeDisabled();

  // The button switches to "Searching" before the asynchronous POST has finished.
  const jobTypes = async (): Promise<string[]> => {
    const jobs = await request.get(`${API_URL}/api/v1/jobs?node=${hostname}`, { headers });
    expect(jobs.ok()).toBeTruthy();
    return (await jobs.json()).jobs.map((j: { command_type: string }) => j.command_type);
  };
  await expect.poll(jobTypes).toContain('patch_scan');
  const types = await jobTypes();
  expect(types).toContain('patch_scan');
  expect(types.filter((type: string) => type === 'patch_install')).toHaveLength(0);
});
