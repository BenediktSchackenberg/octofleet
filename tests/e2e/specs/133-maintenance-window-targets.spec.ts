import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Maintenance windows by target: the node page's device-notification warning links to a new window with the node
// preset, the list shows "Applies to" as a link by UUID and the time zone, the edit dialog changes nothing on
// Cancel and every field on Save, and the node page then lists the window instead of the warning. The group page
// lists its windows. Light and dark.
for (const scheme of ['light', 'dark'] as const) {
test(`maintenance windows: node target from the node page, edit, applies (${scheme})`, async ({ page, request }) => {
  const stamp = `${scheme}-${Date.now()}`;
  const hostname = `e2e-mw-${stamp}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const windowsUrl = `${API_URL}/api/v1/maintenance-windows`;
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows 11 Pro' } } } })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();
  const groupName = `e2e-mw-group-${stamp}`;
  const group = (await (await request.post(`${API_URL}/api/v1/groups`, { headers, data: { name: groupName } })).json()).group;
  expect((await request.post(`${API_URL}/api/v1/groups/${group.id}/members`, { headers, data: { nodeIds: [node.id] } })).ok()).toBeTruthy();
  // the node restarts in a maintenance window after its deadline
  expect((await request.put(`${API_URL}/api/v1/settings/device-notifications/nodes/${node.id}`, { headers,
    data: { settings: { deadline_mode: 'maintenance_window' } } })).ok()).toBeTruthy();
  const name = `e2e-mw-node-${stamp}`;
  const created: string[] = [];

  try {
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 1400, height: 1600 });
    await page.addInitScript(() => { localStorage.setItem('locale', 'en'); localStorage.setItem('timeFormat', '24h'); });

    // 1. the warning on the node page links to a new window for this node
    await page.goto(`/nodes/${node.id}?tab=updates&updates=notifications`, { waitUntil: 'domcontentloaded' });
    const nodeTable = page.getByTestId('device-notifications-node');
    const modeRow = nodeTable.getByTestId('dn-row-deadline_mode');
    await expect(modeRow.getByTestId('dn-no-window')).toHaveText('No maintenance window applies to this node: it restarts at the deadline.');
    const add = modeRow.getByRole('link', { name: 'Add a maintenance window' });
    await expect(add).toHaveAttribute('href', `/settings/maintenance-windows?new=1&target=node&id=${node.id}`);
    await modeRow.screenshot({ path: `screenshots/mw-node-warning-${scheme}.png` });
    await add.click();

    // 2. the form opens with the node preset
    await expect(page).toHaveURL(/\/settings\/maintenance-windows\?new=1&target=node/);
    // the page transition (PageTransition: 0.2 s, keyed by path) renders the new page once more when the old one has
    // faded out - type only after that
    await page.waitForTimeout(600);
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByRole('heading', { name: 'New window' })).toBeVisible();
    await expect(dialog.getByRole('radio', { name: 'Node', exact: true })).toBeChecked();
    await expect(dialog).toContainText(hostname);
    await dialog.getByLabel('Name').fill(name);
    await dialog.getByLabel('Time zone').selectOption('UTC');
    await dialog.screenshot({ path: `screenshots/mw-new-node-preset-${scheme}.png` });
    await dialog.getByRole('button', { name: 'Create', exact: true }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page).toHaveURL(/\/settings\/maintenance-windows$/);

    // 3. the list: "Applies to" links the node by UUID, the time zone per row, the texts name restarts too
    const row = page.getByRole('row', { name: new RegExp(name) });
    const target = row.getByTestId('mw-applies-to').getByRole('link', { name: hostname });
    await expect(target).toHaveAttribute('href', `/nodes/${node.id}`);
    await expect(row.getByTestId('mw-timezone')).toHaveText('UTC');
    await expect(row).toContainText('22:00 - 06:00');
    await expect(page.getByRole('main')).toContainText('Run only in maintenance windows');
    await expect(page.getByRole('main')).toContainText('In a maintenance window');
    const listed = (await (await request.get(windowsUrl, { headers })).json()).windows.find((w: { name: string }) => w.name === name);
    created.push(listed.id);
    expect([listed.target_type, listed.target_id, listed.target_name]).toEqual(['node', node.id, hostname]);
    await page.getByRole('table').screenshot({ path: `screenshots/mw-list-${scheme}.png` });

    // 4. edit, change every field, Cancel: nothing changes
    await row.getByRole('button', { name: `Edit ${name}` }).click();
    const edit = page.getByRole('dialog');
    await expect(edit.getByRole('heading', { name: `Edit ${name}` })).toBeVisible();
    await expect(edit.getByLabel('Name')).toHaveValue(name);
    await expect(edit.getByLabel('Start')).toHaveValue('22:00');
    await edit.getByLabel('Name').fill(`${name}-changed`);
    await edit.getByLabel('Description').fill('changed');
    await edit.getByLabel('Start').fill('01:30');
    await edit.getByLabel('Sun').check();
    await edit.getByLabel('Time zone').selectOption('Europe/Berlin');
    await edit.getByRole('radio', { name: 'Group' }).check();
    await edit.getByRole('combobox', { name: 'Group', exact: true }).fill(groupName);
    await edit.getByRole('option', { name: groupName }).click();
    await edit.getByLabel('Active').uncheck();
    await edit.screenshot({ path: `screenshots/mw-edit-${scheme}.png` });
    await edit.getByRole('button', { name: 'Cancel' }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(row).toContainText('22:00 - 06:00');
    await expect(row.getByTestId('mw-applies-to')).toContainText(hostname);
    await expect(row).toContainText('Active');
    const unchanged = await (await request.get(`${windowsUrl}/${listed.id}`, { headers })).json();
    expect([unchanged.name, unchanged.description, unchanged.start_time, unchanged.timezone, unchanged.is_active, unchanged.target_id])
      .toEqual([name, null, '22:00:00', 'UTC', true, node.id]);

    // opened again it shows the saved values, not the cancelled ones; Save changes them
    await row.getByRole('button', { name: `Edit ${name}` }).click();
    await expect(edit.getByLabel('Name')).toHaveValue(name);
    await expect(edit.getByLabel('Start')).toHaveValue('22:00');
    await expect(edit.getByRole('radio', { name: 'Node', exact: true })).toBeChecked();
    await edit.getByLabel('Start').fill('01:30');
    await edit.getByLabel('Description').fill('night');
    await edit.getByRole('button', { name: 'Save' }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(row).toContainText('01:30 - 06:00');
    await expect(row).toContainText('night');

    // 5. the column's link leads to the node; its deadline row lists the window, the warning is gone
    await target.click();
    await expect(page).toHaveURL(new RegExp(`/nodes/${node.id}`));
    await page.goto(`/nodes/${node.id}?tab=updates&updates=notifications`, { waitUntil: 'domcontentloaded' });
    const windows = page.getByTestId('device-notifications-node').getByTestId('dn-windows');
    await expect(windows.getByRole('link', { name })).toHaveAttribute('href', `/settings/maintenance-windows?edit=${listed.id}`);
    await expect(windows).toContainText('this node');
    await expect(windows).toContainText('UTC');
    await expect(page.getByTestId('dn-no-window')).toHaveCount(0);
    await page.getByTestId('dn-row-deadline_mode').screenshot({ path: `screenshots/mw-node-applies-${scheme}.png` });

    // 6. the group page lists the group's windows
    const groupWindow = await (await request.post(windowsUrl, { headers, data: {
      name: `e2e-mw-group-window-${stamp}`, startTime: '02:00', endTime: '04:00', daysOfWeek: [6], timezone: 'UTC',
      targetType: 'group', targetId: group.id } })).json();
    created.push(groupWindow.id);
    await page.goto(`/groups/${group.id}`, { waitUntil: 'domcontentloaded' });
    const section = page.getByTestId('group-maintenance-windows');
    await expect(section.getByRole('link', { name: `e2e-mw-group-window-${stamp}` })).toBeVisible();
    await expect(section).toContainText('this group');
    await expect(section.getByRole('link', { name: 'Add a maintenance window' }))
      .toHaveAttribute('href', `/settings/maintenance-windows?new=1&target=group&id=${group.id}`);
    await section.screenshot({ path: `screenshots/mw-group-${scheme}.png` });
  } finally {
    for (const id of created) await request.delete(`${windowsUrl}/${id}`, { headers });
    await request.put(`${API_URL}/api/v1/settings/device-notifications/nodes/${node.id}`, { headers, data: { settings: {} } });
    await request.delete(`${API_URL}/api/v1/groups/${group.id}?confirm=true`, { headers });
  }
});
}
