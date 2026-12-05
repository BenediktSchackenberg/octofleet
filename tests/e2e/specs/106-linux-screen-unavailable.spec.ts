import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Screen viewing on Linux: the Linux agent runs as a service without a desktop session and does not
// capture the screen. The node page shows Remote -> Screen greyed out with the reason (no link), the
// screen page reached by an old link says the same instead of offering "Start viewing", and the API
// refuses the session. A Windows node keeps the link and the Start button.
test('Remote -> Screen: not offered on a Linux node, with the reason; offered on Windows', async ({ page, request }) => {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const stamp = Date.now();
  const linux = `e2e-scr-lnx-${stamp}`;
  const windows = `e2e-scr-win-${stamp}`;
  for (const [node, os] of [[linux, 'Ubuntu 24.04.3 LTS'], [windows, 'Microsoft Windows 11 Pro']]) {
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname: node, nodeId: node, system: { os: { name: os } },
    } })).ok()).toBeTruthy();
  }
  const linuxNode = await (await request.get(`${API_URL}/api/v1/nodes/${linux}`, { headers })).json();
  expect(linuxNode.remote).toEqual({ screen: false });
  const refused = await request.post(`${API_URL}/api/v1/screen/start/${linuxNode.id}`, { headers });
  expect(refused.status()).toBe(409);
  await page.addInitScript(() => { if (!localStorage.getItem('locale')) localStorage.setItem('locale', 'en'); });

  // Linux: the menu item is there, greyed out, with the reason, and is not a link
  await page.goto(`/nodes/${linuxNode.id}`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'Remote' }).click();
  const item = page.getByTestId('remote-screen-unavailable');
  await expect(item).toHaveAttribute('aria-disabled', 'true');
  await expect(item).toContainText('Screen');
  await expect(item).toContainText('the Linux agent runs as a service without a desktop');
  await expect(page.locator(`a[href="/nodes/${linuxNode.id}/screen"]`)).toHaveCount(0);
  await page.keyboard.press('Escape');

  // Linux, old link to the screen page: the reason and a link to the terminal, no Start button
  await page.goto(`/nodes/${linuxNode.id}/screen`, { waitUntil: 'domcontentloaded' });
  const notice = page.getByTestId('screen-unavailable');
  await expect(notice.getByRole('heading', { name: 'Screen viewing is not available on this node' })).toBeVisible();
  await expect(notice).toContainText('Screen viewing works on Windows nodes.');
  await expect(notice.getByRole('link', { name: /Remote terminal/ })).toHaveAttribute('href', `/nodes/${linuxNode.id}/terminal`);
  await expect(page.getByRole('button', { name: 'Start viewing' })).toHaveCount(0);

  // the Live view has no Screen tab of its own any more (it asked routes that do not exist); an old
  // link to it opens the screen page, which gives the reason here
  await page.goto(`/nodes/${linuxNode.id}/live`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('button', { name: /^Overview/ })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Screen', exact: true })).toHaveCount(0);
  await page.goto(`/nodes/${linuxNode.id}/live?tab=screen`, { waitUntil: 'domcontentloaded' });
  await expect(page).toHaveURL(new RegExp(`/nodes/${linuxNode.id}/screen$`));
  await expect(page.getByTestId('screen-unavailable')).toBeVisible();

  // German texts too
  await page.evaluate(() => localStorage.setItem('locale', 'de'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('screen-unavailable')).toContainText('Bildschirmansicht ist auf diesem Node nicht verfügbar');
  await page.evaluate(() => localStorage.setItem('locale', 'en'));

  // Windows: the link and the Start button stay
  const windowsNode = await (await request.get(`${API_URL}/api/v1/nodes/${windows}`, { headers })).json();
  expect(windowsNode.remote).toEqual({ screen: true });
  await page.goto(`/nodes/${windowsNode.id}`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'Remote' }).click();
  await expect(page.getByRole('menuitem', { name: 'Screen' })).toHaveAttribute('href', `/nodes/${windowsNode.id}/screen`);
  await expect(page.getByTestId('remote-screen-unavailable')).toHaveCount(0);
  await page.goto(`/nodes/${windowsNode.id}/screen`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('button', { name: 'Start viewing' })).toBeVisible();
  await expect(page.getByTestId('screen-unavailable')).toHaveCount(0);
});
