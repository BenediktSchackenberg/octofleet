import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Provisioning: a job created on the page reaches the queue. It was a 500 - the database's platform type
// had (windows, linux, macos) while the templates and the page use hyperv-gen2, kvm-libvirt, ...
test('provisioning: a new job with a known MAC is created and listed', async ({ page, request }) => {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const image = `e2e-prov-${Date.now()}`;
  expect((await request.post(`${API_URL}/api/v1/provisioning/images`, { headers, data: {
    name: image, display_name: `E2E ${image}`, wim_path: '/images/e2e.wim', os_type: 'windows-server' } })).ok()).toBeTruthy();
  const template = await request.post(`${API_URL}/api/v1/provisioning/templates`, { headers, data: {
    platform: 'baremetal-uefi', display_name: 'Bare Metal (UEFI)', ipxe_template: '#!ipxe\nboot' } });
  expect(template.ok() || (await template.text()).includes('already exists')).toBeTruthy();
  const mac = `02:E2:${Date.now().toString(16).slice(-8).toUpperCase().match(/../g)!.join(':')}`;

  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/provisioning', { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: /^New job$/i }).first().click();
  await expect(page.getByText(/^New provisioning job$/i)).toBeVisible();
  const created = page.waitForResponse((r) => r.url().endsWith('/api/v1/provisioning/tasks') && r.request().method() === 'POST');
  // this page, or the restyled one (ui/pages-operate: a dialog with selects for platform and image)
  const dialog = page.getByRole('dialog');
  if (await dialog.getByLabel('Platform').count() > 0) {
    await dialog.getByPlaceholder('00:15:5D:00:23:03').fill(mac);
    await dialog.getByLabel('Platform').selectOption('baremetal-uefi');
    await dialog.getByLabel('Operating system').selectOption(image);
    await dialog.getByRole('button', { name: 'Create job' }).click();
  } else {
    await page.getByPlaceholder('00:15:5D:00:23:03').fill(mac);
    await page.getByRole('button', { name: new RegExp(`E2E ${image}`) }).click();
    await page.getByRole('button', { name: /^Bare Metal \(UEFI\)/ }).click();
    await page.getByRole('button', { name: 'Create Job' }).click();
  }
  expect((await created).status()).toBe(200);
  await expect(page.getByText(/^New provisioning job$/i)).toHaveCount(0);
  await expect(page.getByText(mac).first()).toBeVisible();

  const tasks = await (await request.get(`${API_URL}/api/v1/provisioning/tasks`, { headers })).json();
  const task = tasks.find((t: any) => t.mac_address === mac);
  expect(task.platform).toBe('baremetal-uefi');
  expect(task.status).toBe('pending');
  await request.delete(`${API_URL}/api/v1/provisioning/tasks/${task.id}`, { headers });
});
