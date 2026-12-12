import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Reboot button: in the node header next to "Reboot required"; the dialog names the node and
// warns about logged-on users; afterwards the node shows the scheduled reboot and can cancel it, and
// "Reboot required" stays until the node reports after the reboot
test('Reboot button: dialog with warnings, scheduled reboot, cancel', async ({ page, request }) => {
  const hostname = `e2e-reboot-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'CachyOS Linux' } },
    updates: { packageManager: 'pacman', totalUpdates: 1, securityUpdates: 0, rebootRequired: true,
      updates: [{ name: 'vim', newVersion: '9.1.1-1', repository: 'extra', security: false }] } } })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/live-data`, { headers, data: {
    nodeId: hostname, loggedOnUsers: [{ user: 'anna', session: 'tty2', since: null }] } })).ok()).toBeTruthy();

  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByText('Reboot required')).toBeVisible();

  // "Reboot required" once, in the header (not again on the Updates tab); the header's Reboot button
  await expect(page.getByText('Reboot required')).toHaveCount(1);
  await page.getByRole('button', { name: 'Reboot', exact: true }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText(`Reboot ${hostname}`);
  await expect(dialog).toContainText('Logged on: anna (tty2)');
  const submit = dialog.getByRole('button', { name: 'Reboot', exact: true });
  // a logged-on user must be acknowledged first
  await expect(submit).toBeDisabled();
  await dialog.getByRole('radio').nth(1).check();   // in N minutes
  await dialog.getByLabel('In', { exact: true }).selectOption('30');
  await dialog.getByRole('checkbox').click();
  await expect(submit).toBeEnabled();
  await submit.click();
  await expect(page.getByText(/Reboot sent/)).toBeVisible();

  // scheduled: shown once (in the header) with Cancel, next to "Reboot required", which stays until the
  // node reports after the reboot
  await expect(page.getByText(/Reboot requested/)).toHaveCount(1);
  await expect(page.getByRole('button', { name: /Cancel reboot/ })).toHaveCount(1);
  await expect(page.getByText('Reboot required')).toBeVisible();
  await page.getByRole('button', { name: /Cancel reboot/ }).click();
  await expect(page.getByText(/Cancelling the reboot/)).toBeVisible();
});

// Fleet updates: a planned reboot shows on the row with Cancel reboot instead of the reboot state and button
test('Fleet updates: the row cancels a planned reboot', async ({ page, request }) => {
  const hostname = `e2e-reboot-row-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'CachyOS Linux' } },
    updates: { packageManager: 'pacman', totalUpdates: 1, securityUpdates: 0, rebootRequired: true,
      updates: [{ name: 'vim', newVersion: '9.1.1-1', repository: 'extra', security: false }] } } })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();
  expect((await request.post(`${API_URL}/api/v1/nodes/reboot`, { headers,
    data: { node_ids: [node.id], when: 'in', minutes: 30 } })).ok()).toBeTruthy();

  await page.goto(`/patches/updates?q=${hostname}`, { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  const row = page.getByRole('row').filter({ hasText: hostname });
  await expect(row).toContainText('Reboot requested');
  await expect(row).not.toContainText('Reboot pending');
  await row.getByRole('button', { name: `Cancel the reboot of ${hostname}` }).click();
  await expect(page.getByText(`Cancelling the reboot of ${hostname}`)).toBeVisible();
  // the cancel job withdraws it: the row shows the node's own state and the Reboot button again
  await expect(row).toContainText('Reboot pending');
  await expect(row.getByRole('button', { name: `Reboot ${hostname}` })).toBeVisible();
});
