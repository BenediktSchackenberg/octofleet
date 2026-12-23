import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// A group's device notifications on its own page: one line (what is in effect and where it comes from) and the switch
// "Own settings for this group". On: the table opens, a value is saved, a reload shows it open; off: after a
// confirmation the group's settings are removed and it inherits again. Deleting the group leaves no settings behind.
// A sub-group names its parent group as the source. Light and dark, 1440 px wide.
for (const scheme of ['light', 'dark'] as const) {
test(`group page: device notifications switch, save, remove (${scheme})`, async ({ page, request }) => {
  const stamp = `${scheme}-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const base = `${API_URL}/api/v1/settings/device-notifications`;
  const parentName = `e2e-gdn-parent-${stamp}`;
  const parent = (await (await request.post(`${API_URL}/api/v1/groups`, { headers, data: { name: parentName } })).json()).group;
  const group = (await (await request.post(`${API_URL}/api/v1/groups`, { headers,
    data: { name: `e2e-gdn-${stamp}`, parentId: parent.id } })).json()).group;

  try {
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 1440, height: 1600 });
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    await page.goto(`/groups/${group.id}`, { waitUntil: 'domcontentloaded' });
    const section = page.getByTestId('group-device-notifications');
    const summary = section.getByTestId('dn-summary');
    const ownSwitch = section.getByTestId('dn-own-switch');

    // 1. inherited: one line and the switch, no table
    await expect(summary).toContainText('Inherited');
    await expect(ownSwitch).toHaveAttribute('aria-checked', 'false');
    await expect(section.getByTestId('device-notifications-group')).toHaveCount(0);
    await section.screenshot({ path: `screenshots/group-dn-inherited-${scheme}.png` });

    // the parent group sets the deadline: the sub-group names it as the source, linked by UUID
    expect((await request.put(`${base}/groups/${parent.id}`, { headers, data: { settings: { deadline_hours: 24 } } })).ok()).toBeTruthy();
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(summary).toContainText(`Inherited from group ${parentName}`);
    await expect(summary).toContainText('restart deadline 24 h');
    await expect(summary.getByRole('link', { name: parentName })).toHaveAttribute('href', `/groups/${parent.id}#device-notifications`);

    // 2. switch on: the table opens with the inherited values in effect, nothing copied yet
    await ownSwitch.click();
    await expect(ownSwitch).toHaveAttribute('aria-checked', 'true');
    const table = section.getByTestId('device-notifications-group');
    await expect(section.getByTestId('dn-own-hint')).toBeVisible();
    await expect(table.getByTestId('dn-effective-deadline_hours')).toHaveText('24 h');
    await expect(table.getByTestId('dn-row-deadline_hours').getByRole('cell').last()).toHaveText(`Group ${parentName}`);
    await expect(table.getByRole('button', { name: 'Save' })).toBeDisabled();

    // 3. a value of its own, saved
    await table.getByRole('spinbutton', { name: 'Deadline' }).fill('6');
    await table.getByRole('button', { name: 'Save' }).click();
    await expect(table.getByRole('button', { name: 'Save' })).toBeDisabled();
    await expect(summary).toContainText('Own settings of this group');

    // 4. a reload: open, with the group's own value
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(ownSwitch).toHaveAttribute('aria-checked', 'true');
    await expect(table.getByTestId('dn-effective-deadline_hours')).toHaveText('6 h');
    await expect(table.getByTestId('dn-row-deadline_hours').getByRole('spinbutton')).toHaveValue('6');
    await expect(summary).toContainText('restart deadline 6 h');
    await section.screenshot({ path: `screenshots/group-dn-own-${scheme}.png` });
    expect((await (await request.get(`${base}/groups/${group.id}`, { headers })).json()).settings).toEqual({ deadline_hours: 6 });

    // 5. switch off: confirmation, then the group inherits again
    await ownSwitch.click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toContainText("The group's own settings are removed; it inherits again.");
    await page.screenshot({ path: `screenshots/group-dn-confirm-${scheme}.png` });
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await expect(ownSwitch).toHaveAttribute('aria-checked', 'true');
    // the closing dialog's overlay takes a click on the switch until it has faded out
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await ownSwitch.click();
    await page.getByRole('dialog').getByTestId('dn-own-remove').click();
    await expect(ownSwitch).toHaveAttribute('aria-checked', 'false');
    await expect(section.getByTestId('device-notifications-group')).toHaveCount(0);
    await expect(summary).toContainText(`Inherited from group ${parentName}`);
    expect((await (await request.get(`${base}/groups/${group.id}`, { headers })).json()).own).toBe(false);
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(ownSwitch).toHaveAttribute('aria-checked', 'false');

    // "Show settings": the table read-only while the group has none of its own
    await section.getByTestId('dn-toggle').click();
    await expect(section.getByTestId('device-notifications-group').getByRole('spinbutton', { name: 'Deadline' })).toBeDisabled();

    // 6. deleting a group with its own settings leaves none behind (the delete names them first)
    expect((await request.put(`${base}/groups/${group.id}`, { headers, data: { settings: { enabled: false } } })).ok()).toBeTruthy();
    const uses = (await (await request.get(`${API_URL}/api/v1/groups/${group.id}/usage`, { headers })).json()).uses;
    expect(uses.map((u: { kind: string }) => u.kind)).toContain('notification_settings');
    expect((await request.delete(`${API_URL}/api/v1/groups/${group.id}?confirm=true`, { headers })).ok()).toBeTruthy();
    const listed = (await (await request.get(`${base}/groups`, { headers })).json()).groups;
    expect(listed.map((g: { id: string }) => g.id)).not.toContain(group.id);
    expect((await request.get(`${base}/groups/${group.id}`, { headers })).status()).toBe(404);
  } finally {
    await request.delete(`${API_URL}/api/v1/groups/${group.id}?confirm=true`, { headers });
    await request.delete(`${API_URL}/api/v1/groups/${parent.id}?confirm=true`, { headers });
  }
});
}
