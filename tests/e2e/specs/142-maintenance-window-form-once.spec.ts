import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// "Add a maintenance window" on the node page opens the form on Settings -> Maintenance windows once: the dialog
// element is added to the page exactly once (counted from the node page on), it stays the same element, and it shows
// the node preset. Before the fix the page transition rendered the new page twice (once in the old page's fading
// container, once after it), so the form opened, closed and opened again. Light and dark.
for (const scheme of ['light', 'dark'] as const) {
test(`maintenance window form opens once from the node page (${scheme})`, async ({ page, request }) => {
  const stamp = `${scheme}-${Date.now()}`;
  const hostname = `e2e-mwonce-${stamp}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows 11 Pro' } } } })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();
  expect((await request.put(`${API_URL}/api/v1/settings/device-notifications/nodes/${node.id}`, { headers,
    data: { settings: { deadline_mode: 'maintenance_window' } } })).ok()).toBeTruthy();

  try {
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 1400, height: 1600 });
    await page.addInitScript(() => {
      localStorage.setItem('locale', 'en');
      // counts every dialog element added to the page (client-side navigation keeps this observer)
      const w = window as unknown as { __dialogsAdded: number };
      w.__dialogsAdded = 0;
      new MutationObserver((records) => {
        for (const r of records) for (const n of Array.from(r.addedNodes)) {
          if (!(n instanceof Element)) continue;
          if (n.matches('[role="dialog"]')) w.__dialogsAdded += 1;
          w.__dialogsAdded += n.querySelectorAll('[role="dialog"]').length;
        }
      }).observe(document, { childList: true, subtree: true });
    });

    await page.goto(`/nodes/${node.id}?tab=updates&updates=notifications`, { waitUntil: 'domcontentloaded' });
    const add = page.getByTestId('dn-row-deadline_mode').getByRole('link', { name: 'Add a maintenance window' });
    await expect(add).toHaveAttribute('href', `/settings/maintenance-windows?new=1&target=node&id=${node.id}`);
    expect(await page.evaluate(() => (window as unknown as { __dialogsAdded: number }).__dialogsAdded)).toBe(0);
    await add.click();

    await expect(page).toHaveURL(/\/settings\/maintenance-windows\?new=1&target=node/);
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByRole('heading', { name: 'New window' })).toBeVisible();
    await dialog.evaluate((el) => { (el as HTMLElement).dataset.e2eFirst = '1'; });
    // longer than the page transition: nothing mounts the form again
    await page.waitForTimeout(1500);
    await expect(dialog).toHaveCount(1);
    await expect(dialog).toHaveAttribute('data-e2e-first', '1');
    expect(await page.evaluate(() => (window as unknown as { __dialogsAdded: number }).__dialogsAdded)).toBe(1);
    // the preset is kept
    await expect(dialog.getByRole('radio', { name: 'Node', exact: true })).toBeChecked();
    await expect(dialog).toContainText(hostname);
    await dialog.screenshot({ path: `screenshots/mw-form-once-${scheme}.png` });

    // typing stays: the form is not replaced
    await dialog.getByLabel('Name').fill(`e2e-mwonce-name-${stamp}`);
    await page.waitForTimeout(300);
    await expect(dialog.getByLabel('Name')).toHaveValue(`e2e-mwonce-name-${stamp}`);
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(page).toHaveURL(/\/settings\/maintenance-windows$/);
  } finally {
    await request.put(`${API_URL}/api/v1/settings/device-notifications/nodes/${node.id}`, { headers, data: { settings: {} } });
  }
});
}
