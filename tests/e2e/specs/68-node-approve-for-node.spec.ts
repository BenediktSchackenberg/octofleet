import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The Updates tab says before an install how many updates are approved and links to the rules; a user
// who may approve can approve the rest for this node only while installing (the request says so and
// the server records it), someone who may not gets only the approved ones.
test('Linux updates: approval shown up front, approve for this node and install', async ({ page, request }) => {
  const hostname = `e2e-approve-node-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'Ubuntu 26.04 LTS' } },
    updates: { packageManager: 'apt', totalUpdates: 2, securityUpdates: 0, updates: [
      { name: 'openssl', newVersion: '3.5.1-1ubuntu2.1', repository: 'resolute-updates', security: false },
      { name: 'systemd', newVersion: '259.2-1ubuntu3.1', repository: 'resolute-updates', security: false },
    ] } } })).ok()).toBeTruthy();
  // what the approval rules say for this node: systemd approved, openssl not
  await page.route('**/api/v1/patches/linux-approved/**', (route) => route.fulfill({ json: {
    release: 'ubuntu-26.04', package_manager: 'apt', security_data: true, updates: [
      { name: 'openssl', state: 'not_approved' }, { name: 'systemd', state: 'approved' }] } }));

  // an approval for this node whose installation still runs: the line says so (not a rule)
  await page.route('**/api/v1/patches/node-approval/**', (route) => route.fulfill({ json: { approval: {
    approved_at: new Date().toISOString(), by: 'admin', count: 1, job_id: 'e2e', status: 'running',
    updates: ['openssl 3.5.1-1ubuntu2.1'] } } }));
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });

  // systemd by the rules, openssl for this node while its installation runs: both count
  await expect(page.getByText(/2 of 2 approved \(1 for this node by admin, .* - installing\)/)).toBeVisible();
  await expect(page.getByRole('link', { name: 'Approval rules' })).toHaveAttribute('href', '/patches/linux-rules');

  // the admin may approve: the dialog names what is not approved and offers to approve it here
  await page.getByRole('button', { name: /Install updates/ }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('Not approved yet (1): openssl');
  await expect(dialog).toContainText('approves them for this node only');
  const sent = page.waitForRequest((r) => r.url().endsWith('/api/v1/jobs') && r.method() === 'POST');
  await dialog.getByRole('button', { name: 'Approve for this node and install' }).click();
  const body = (await sent).postDataJSON();
  expect(body.commandType).toBe('patch_install');
  expect(body.commandData.approveForNode).toBe(true);
  expect(body.commandData.all).toBe(true);

  await page.evaluate(() => localStorage.removeItem('locale'));
});
