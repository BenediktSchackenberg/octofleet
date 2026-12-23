import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Settings -> Device notifications: the fleet default as one settings table (this level, in effect, set by),
// a group that overrides it, the node's view (Updates -> Device notifications) with each value's origin, and
// a restart the user postponed in one line next to the node's reboot badge, and one the user left to themselves
// ("Restart later myself", bounded by the deadline), a restart Windows refused and whether the restart notice reached
// a signed-on user. Light and dark.
for (const scheme of ['light', 'dark'] as const) {
test(`device notifications: fleet, group, node and a postponed restart (${scheme})`, async ({ page, request }) => {
  test.slow();   // the restart lines' refresh is waited for (15 s), not reloaded
  const stamp = `${scheme}-${Date.now()}`;
  const hostname = `e2e-dn-${stamp}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const base = `${API_URL}/api/v1/settings/device-notifications`;
  const before = (await (await request.get(base, { headers })).json()).settings;

  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows 11 Pro' } } } })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();
  const groupName = `e2e-dn-group-${stamp}`;
  const group = (await (await request.post(`${API_URL}/api/v1/groups`, { headers, data: { name: groupName } })).json()).group;
  expect((await request.post(`${API_URL}/api/v1/groups/${group.id}/members`, { headers, data: { nodeIds: [node.id] } })).ok()).toBeTruthy();
  expect((await request.put(`${base}/groups/${group.id}`, { headers, data: { settings: { deadline_hours: 12 } } })).ok()).toBeTruthy();

  try {
    await page.emulateMedia({ colorScheme: scheme });
    // tall enough that the sections' screenshots are not cut by the page's scroll container
    await page.setViewportSize({ width: 1400, height: 2200 });
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    await page.goto('/settings/device-notifications', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { level: 1, name: 'Device notifications' })).toBeVisible();
    const fleet = page.getByTestId('device-notifications-fleet');
    await expect(fleet).toContainText('Hidden notifications never hide the deadline');
    await expect(fleet.getByTestId('dn-effective-postpone_steps')).toHaveText('15 min, 30 min, 1 h, 4 h, 8 h');
    await expect(fleet.getByTestId('dn-effective-final_countdown_minutes')).toHaveText('15 min');
    // users may cancel the restart (bounded by the deadline): on by default, three days of deadline
    if (before.user_cancel === undefined) await expect(fleet.getByTestId('dn-effective-user_cancel')).toHaveText('On');
    if (before.deadline_hours === undefined) await expect(fleet.getByTestId('dn-effective-deadline_hours')).toHaveText('72 h');
    await expect(fleet.getByTestId('dn-row-user_cancel').getByText('Users may cancel the restart'))
      .toHaveAttribute('title', /at the latest at the deadline/);
    await expect(fleet.getByTestId('dn-row-deadline_hours').getByText('Deadline', { exact: true }))
      .toHaveAttribute('title', /Windows itself has no fixed restart limit without a deadline policy/);

    // the fleet default: 2 postpones, saved and shown after a reload with its origin
    const save = fleet.getByRole('button', { name: 'Save' });
    await expect(save).toBeDisabled();
    await fleet.getByRole('spinbutton', { name: 'Postpones allowed' }).fill('2');
    await expect(fleet.getByTestId('dn-effective-max_postpones')).toHaveText('2');
    await save.click();
    await expect(save).toBeDisabled();
    await page.reload({ waitUntil: 'domcontentloaded' });
    const row = page.getByTestId('device-notifications-fleet').getByTestId('dn-row-max_postpones');
    await expect(row.getByRole('spinbutton')).toHaveValue('2');
    await expect(row.getByRole('cell').last()).toHaveText('Fleet default');

    // hiding the restart notice says what still happens
    await page.getByTestId('device-notifications-fleet').getByRole('combobox', { name: 'Restart notice' }).selectOption('off');
    await expect(page.getByTestId('device-notifications-fleet'))
      .toContainText('Users get no restart notice: devices restart at the planned time without asking.');
    await page.getByTestId('device-notifications-fleet').getByRole('combobox', { name: 'Restart notice' }).selectOption('');

    // fleet page: the Windows active hours and one line for Linux; the settings only the Windows agent acts on are marked
    const fleetTable = page.getByTestId('device-notifications-fleet');
    await expect(fleetTable.getByTestId('dn-linux-line')).toHaveText('Linux nodes: at the deadline');
    await expect(fleetTable.getByTestId('dn-windows-only')).toHaveCount(5);
    await expect(fleetTable.getByTestId('dn-row-restart_show').getByTestId('dn-windows-only')).toHaveCount(0);
    await page.getByTestId('dn-fleet').screenshot({ path: `screenshots/device-notifications-fleet-${scheme}.png` });

    // the group that overrides the deadline: listed here, set on its own page (by UUID, the name as text)
    const groups = page.getByTestId('dn-groups');
    await groups.screenshot({ path: `screenshots/device-notifications-group-${scheme}.png` });
    const groupLink = groups.getByRole('link', { name: groupName });
    await expect(groupLink).toHaveAttribute('href', `/groups/${group.id}#device-notifications`);
    await groupLink.click();
    await expect(page).toHaveURL(new RegExp(`/groups/${group.id}#device-notifications`));
    const groupTable = page.getByTestId('group-device-notifications').getByTestId('device-notifications-group');
    await expect(groupTable.getByTestId('dn-effective-deadline_hours')).toHaveText('12 h');
    await expect(groupTable.getByTestId('dn-row-deadline_hours').getByRole('cell').last()).toHaveText(`Group ${groupName}`);
    await expect(groupTable.getByTestId('dn-row-max_postpones').getByRole('cell').last()).toHaveText('Fleet default');
    await expect(groupTable.getByTestId('dn-linux-line')).toHaveText('Linux nodes: at the deadline');
    await expect(groupTable.getByTestId('dn-row-screen_share_consent').getByTestId('dn-windows-only')).toHaveText('Windows only');
    // an older link to the settings page with ?group= opens the group page
    await page.goto(`/settings/device-notifications?group=${group.id}`, { waitUntil: 'domcontentloaded' });
    await expect(page).toHaveURL(new RegExp(`/groups/${group.id}#device-notifications`));
    await expect(page.getByTestId('group-device-notifications').getByTestId('dn-own-switch')).toHaveAttribute('aria-checked', 'true');

    // the node: each value with where it comes from
    await page.goto(`/nodes/${node.id}?tab=updates&updates=notifications`, { waitUntil: 'domcontentloaded' });
    // no own settings yet: one line (on, from its group: the nearest level that sets anything) and the switch; the table opens with it
    const nodeSection = page.getByTestId('dn-section-node');
    await expect(nodeSection.getByTestId('dn-summary')).toContainText(`Inherited from group ${groupName} (on:`);
    await expect(nodeSection.getByTestId('dn-summary')).toContainText('restart deadline 12 h');
    await expect(page.getByTestId('device-notifications-node')).toHaveCount(0);
    await nodeSection.getByTestId('dn-own-switch').click();
    const nodeTable = page.getByTestId('device-notifications-node');
    await expect(nodeTable.getByTestId('dn-effective-deadline_hours')).toHaveText('12 h');
    await expect(nodeTable.getByTestId('dn-row-deadline_hours').getByRole('link', { name: `Group ${groupName}` })).toBeVisible();
    await expect(nodeTable.getByTestId('dn-row-max_postpones').getByRole('link', { name: 'Fleet default' })).toBeVisible();
    await expect(nodeTable.getByTestId('dn-row-final_countdown_minutes').getByRole('cell').last()).toHaveText('Built-in default');
    // the node turns "Users may cancel the restart" off for itself
    await nodeTable.getByRole('combobox', { name: 'Users may cancel the restart' }).selectOption('off');
    await nodeTable.getByRole('button', { name: 'Save' }).click();
    await expect(nodeTable.getByTestId('dn-effective-user_cancel')).toHaveText('Off');
    await expect(nodeTable.getByTestId('dn-row-user_cancel').getByRole('cell').last()).toHaveText('This node');
    const policy = await (await request.get(`${base}/nodes/${node.id}`, { headers })).json();
    expect(policy.agent.user_cancel).toBe(false);
    expect(policy.agent.deadline_hours).toBe(12);

    // "When the deadline restart happens": each choice with its help; in a maintenance window without one for the
    // node, the node page says it falls back to the deadline
    const modeRow = nodeTable.getByTestId('dn-row-deadline_mode');
    await expect(modeRow.getByTestId('dn-deadline-mode-help')).toContainText("Outside the PC's active hours");
    await expect(modeRow.getByTestId('dn-deadline-mode-help')).toContainText('In a maintenance window');
    // a Windows node's help names only what applies to Windows
    await expect(modeRow.getByTestId('dn-deadline-mode-help')).not.toContainText('Linux');
    await nodeTable.getByRole('combobox', { name: 'When the deadline restart happens' }).selectOption('maintenance_window');
    await nodeTable.getByRole('button', { name: 'Save' }).click();
    await expect(nodeTable.getByTestId('dn-effective-deadline_mode')).toHaveText('In a maintenance window');
    await expect(nodeTable.getByTestId('dn-no-window')).toHaveText('No maintenance window applies to this node: it restarts at the deadline.');
    await expect(nodeTable.getByTestId('dn-effective-grace_hours')).toHaveText('24 h');
    await modeRow.screenshot({ path: `screenshots/node-deadline-mode-${scheme}.png` });
    const withMode = await (await request.get(`${base}/nodes/${node.id}`, { headers })).json();
    expect(withMode.agent.deadline_mode).toBe('maintenance_window');
    expect(withMode.agent.maintenance_windows).toEqual([]);

    // a planned restart (not postponed) names the forced time and why on the node line
    {
      const t0 = Date.now();
      expect((await request.post(`${API_URL}/api/v1/agent/restart/${hostname}`, { headers, data: {
        state: 'planned', planned_at: new Date(t0 + 3_600_000).toISOString(), restart_at: new Date(t0 + 3_600_000).toISOString(),
        deadline: new Date(t0 + 30 * 3_600_000).toISOString(), postpones_used: 0, postpones_max: 2, deadline_reason: 'active_hours' } })).ok()).toBeTruthy();
      await page.reload({ waitUntil: 'domcontentloaded' });
      const deadlineLine = page.getByTestId('restart-deadline').first();
      await expect(deadlineLine).toContainText('At the latest');
      await expect(deadlineLine).toContainText("(after the PC's active hours)");
      await page.screenshot({ path: `screenshots/node-restart-deadline-why-${scheme}.png` });
      // no notice report (an older agent): no notice line
      await expect(page.getByTestId('restart-notice')).toHaveCount(0);

      // the notice did not reach anybody yet: a warning line; once a user signed on and saw it: muted, with the time.
      // The page follows the agent's reports without a reload: nothing while the tab is hidden, one refresh at once
      // when it is shown again, then every 15 s while the restart is planned
      await page.evaluate(() => {
        Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
        document.dispatchEvent(new Event('visibilitychange'));
      });
      expect((await request.post(`${API_URL}/api/v1/agent/restart/${hostname}`, { headers, data: {
        state: 'notice', notice: 'nobody_signed_on', notice_at: new Date(t0).toISOString() } })).ok()).toBeTruthy();
      await page.waitForTimeout(16_000);
      await expect(page.getByTestId('restart-notice')).toHaveCount(0);   // hidden: not refreshed
      await page.evaluate(() => {
        delete (document as unknown as { visibilityState?: string }).visibilityState;
        document.dispatchEvent(new Event('visibilitychange'));
      });
      const notice = page.getByTestId('restart-notice').first();
      await expect(notice).toHaveText('Notice not delivered yet - nobody signed on', { timeout: 5_000 });   // shown again: at once
      await expect(notice).toHaveClass(scheme === 'dark' ? /dark:text-amber-400/ : /text-amber-600/);   // the warning tone
      await page.screenshot({ path: `screenshots/node-restart-notice-pending-${scheme}.png` });
      expect((await request.post(`${API_URL}/api/v1/agent/restart/${hostname}`, { headers, data: {
        state: 'notice', notice: 'shown', notice_at: new Date(t0 + 120_000).toISOString() } })).ok()).toBeTruthy();
      // no reload: the 15 s refresh of a planned restart shows it
      await expect(page.getByTestId('restart-notice').first()).toContainText('Notice shown ', { timeout: 20_000 });
      await expect(page.getByTestId('restart-notice').first()).toHaveClass(/text-muted-foreground/);
      await page.screenshot({ path: `screenshots/node-restart-notice-shown-${scheme}.png` });
    }

    // the agent reports a postpone: one line next to the reboot badge, details as hover text
    const now = Date.now();
    const iso = (ms: number) => new Date(ms).toISOString();
    expect((await request.post(`${API_URL}/api/v1/agent/restart/${hostname}`, { headers, data: {
      state: 'postponed', planned_at: iso(now + 3_600_000), restart_at: iso(now + 7_200_000), deadline: iso(now + 12 * 3_600_000),
      postpones_used: 1, postpones_max: 2, postponed_by: 'CONTOSO\\anna', postponed_at: iso(now) } })).ok()).toBeTruthy();
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('device-notifications-node')).toBeVisible();
    const line = page.getByTestId('restart-postponed').first();
    await expect(line).toContainText('Restart postponed by CONTOSO\\anna to');
    await expect(line).toContainText('(1 of 2 postpones used, deadline');
    await expect(line).toHaveAttribute('title', /First planned for .* · postponed at /);
    await page.screenshot({ path: `screenshots/node-restart-postponed-${scheme}.png` });

    // "Restart later myself": the line names the deadline, the reboot stays shown (at the deadline)
    expect((await request.post(`${API_URL}/api/v1/agent/restart/${hostname}`, { headers, data: {
      state: 'postponed', planned_at: iso(now + 3_600_000), restart_at: iso(now + 12 * 3_600_000), deadline: iso(now + 12 * 3_600_000),
      postpones_used: 1, postpones_max: 2, postponed_by: 'CONTOSO\\anna', postponed_at: iso(now), left_to_user: true } })).ok()).toBeTruthy();
    await page.reload({ waitUntil: 'domcontentloaded' });
    const left = page.getByTestId('restart-postponed').first();
    await expect(left).toContainText('Restart left to the user by CONTOSO\\anna - at the latest');
    await expect(left).not.toContainText('postpones used');
    await page.screenshot({ path: `screenshots/node-restart-left-to-user-${scheme}.png` });
    await page.getByTestId('node-device-notifications').screenshot({ path: `screenshots/node-device-notifications-${scheme}.png` });

    // Windows refused the restart (error 1191, shutdown.exe too): the failure in the danger tone next to the planned
    // restart, which stays shown - also long after its time - until a new plan or a cancel
    expect((await request.post(`${API_URL}/api/v1/agent/restart/${hostname}`, { headers, data: {
      state: 'failed', planned_at: iso(now - 7_200_000), restart_at: iso(now - 7_200_000), deadline: iso(now + 60 * 3_600_000),
      postpones_used: 0, postpones_max: 2, failed_at: iso(now - 7_198_000), error_code: 1191,
      error: 'The system shutdown cannot be initiated because there are other users logged on.' } })).ok()).toBeTruthy();
    await page.reload({ waitUntil: 'domcontentloaded' });
    const failed = page.getByTestId('restart-failed').first();
    await expect(failed).toContainText(`Restart failed on ${hostname} at`);
    await expect(failed).toContainText(': The system shutdown cannot be initiated because there are other users logged on.');
    await expect(failed).toHaveClass(/text-red-600/);   // the danger tone (dark: red-400)
    await page.screenshot({ path: `screenshots/node-restart-failed-${scheme}.png` });
    expect((await request.post(`${API_URL}/api/v1/agent/restart/${hostname}`, { headers, data: { state: 'cancelled' } })).ok()).toBeTruthy();
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('device-notifications-node')).toBeVisible();
    await expect(page.getByTestId('restart-failed')).toHaveCount(0);
  } finally {
    await request.put(base, { headers, data: { settings: before } });
    await request.delete(`${API_URL}/api/v1/groups/${group.id}?confirm=true`, { headers });
  }
});
}

// A Linux node (agent 0.6.0): the restart notice is a desktop notification, the plan the same as on Windows. The node
// page offers Updates -> Device notifications next to the package updates (no Windows Update history or client), and
// the node line shows the agent's plan - planned with the forced time and why, postponed by the session's user, left to
// the user, refused by the system (systemctl's message) - like a Windows node's. Light and dark.
for (const scheme of ['light', 'dark'] as const) {
test(`device notifications: a Linux node with a restart plan (${scheme})`, async ({ page, request }) => {
  const hostname = `e2e-dn-lnx-${scheme}-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'Ubuntu 24.04.1 LTS' } },
    updates: { packageManager: 'apt', totalUpdates: 1, securityUpdates: 0, rebootRequired: true, updates: [
      { name: 'linux-image-generic', newVersion: '6.8.0-51.52', arch: 'amd64', installedVersion: '6.8.0-50.51',
        repository: 'noble-updates', security: false }] } } })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();
  const report = (data: Record<string, unknown>) =>
    request.post(`${API_URL}/api/v1/agent/restart/${hostname}`, { headers, data });
  const now = Date.now();
  const iso = (ms: number) => new Date(ms).toISOString().replace(/\.\d{3}Z$/, 'Z');   // the Linux agent's UTC times

  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1600 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));

  // the device notifications view: on a Linux node too, without the Windows-only views
  await page.goto(`/nodes/${node.id}?tab=updates&updates=notifications`, { waitUntil: 'domcontentloaded' });
  const views = page.getByRole('tablist', { name: 'Updates views' });
  await expect(views.getByRole('tab')).toHaveText(['Available and installed', 'Device notifications']);
  // no own settings: one line; the switch opens the table
  await page.getByTestId('dn-section-node').getByTestId('dn-own-switch').click();
  const nodeTable = page.getByTestId('device-notifications-node');
  await expect(nodeTable.getByTestId('dn-effective-final_countdown_minutes')).toHaveText('15 min');
  await expect(nodeTable.getByTestId('dn-row-restart_show').getByText('Restart notice', { exact: true }))
    .toHaveAttribute('title', /a desktop notification on Linux/);
  // the Linux agent shows no "update installed" notice and has no screen sharing: not used, no value that seems to act
  for (const field of ['update_installed_show', 'update_installed_text', 'screen_share_consent', 'screen_share_show', 'screen_share_text']) {
    const row = nodeTable.getByTestId(`dn-row-${field}`);
    await expect(row.getByTestId('dn-windows-only')).toHaveText('Windows only');
    await expect(nodeTable.getByTestId(`dn-effective-${field}`)).toHaveText('Not used on Linux nodes');
    await expect(row.getByRole('cell').last()).toHaveText('');
    await expect(row.getByRole('cell').nth(1).locator('select, input')).toBeDisabled();
  }
  await expect(nodeTable.getByTestId('dn-effective-restart_show')).not.toHaveText('Not used on Linux nodes');
  await nodeTable.getByTestId('dn-row-update_installed_show').screenshot({ path: `screenshots/node-linux-windows-only-${scheme}.png` });
  // Linux has no active hours: neither offered nor explained on a Linux node
  const modeRow = nodeTable.getByTestId('dn-row-deadline_mode');
  await expect(modeRow.getByTestId('dn-deadline-mode-help')).not.toContainText('active hours');
  await expect(modeRow.getByTestId('dn-deadline-mode-help')).toContainText('In a maintenance window');
  const modeSelect = nodeTable.getByRole('combobox', { name: 'When the deadline restart happens' });
  await expect(modeSelect.locator('option')).toHaveText(['Inherit', 'At the deadline', 'In a maintenance window']);
  // a node value "outside active hours" (set before, kept as it is): shown as at the deadline with the note
  const base = `${API_URL}/api/v1/settings/device-notifications`;
  expect((await request.put(`${base}/nodes/${node.id}`, { headers, data: { settings: { deadline_mode: 'active_hours' } } })).ok()).toBeTruthy();
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(nodeTable.getByTestId('dn-effective-deadline_mode')).toContainText('At the deadline');
  await expect(nodeTable.getByTestId('dn-linux-no-active-hours')).toHaveText('Linux nodes have no active hours - at the deadline');
  await expect(modeSelect).toHaveValue('active_hours');
  await expect(modeSelect.locator('option:checked')).toHaveText('At the deadline');
  await expect(nodeTable.getByTestId('dn-linux-stored-active-hours')).toBeVisible();
  await expect(nodeTable.getByTestId('dn-row-deadline_mode').getByRole('cell').last()).toHaveText('This node');
  await modeRow.screenshot({ path: `screenshots/node-linux-deadline-mode-${scheme}.png` });
  const stored = await (await request.get(`${base}/nodes/${node.id}`, { headers })).json();
  expect([stored.settings.deadline_mode, stored.agent.deadline_mode]).toEqual(['active_hours', 'deadline']);

  // planned by the agent: the forced time and why
  expect((await report({ state: 'planned', job_id: null, planned_at: iso(now + 3_600_000), restart_at: iso(now + 3_600_000),
    deadline: iso(now + 26 * 3_600_000), deadline_reason: 'maintenance_window', postpones_used: 0, postpones_max: 3,
    left_to_user: false, postponed_by: null, postponed_at: null, error: null, error_code: null, failed_at: null })).ok()).toBeTruthy();
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('restart-deadline').first()).toContainText('(in the maintenance window)');

  // postponed in the desktop notice by the session's user
  expect((await report({ state: 'postponed', job_id: null, planned_at: iso(now + 3_600_000), restart_at: iso(now + 7_200_000),
    deadline: iso(now + 26 * 3_600_000), deadline_reason: 'maintenance_window', postpones_used: 1, postpones_max: 3,
    postponed_by: 'anna', postponed_at: iso(now), left_to_user: false })).ok()).toBeTruthy();
  await page.reload({ waitUntil: 'domcontentloaded' });
  const line = page.getByTestId('restart-postponed').first();
  await expect(line).toContainText('Restart postponed by anna to');
  await expect(line).toContainText('(1 of 3 postpones used, deadline');
  await page.screenshot({ path: `screenshots/node-linux-restart-postponed-${scheme}.png` });

  // the system refused the restart: systemctl's message and exit code
  expect((await report({ state: 'failed', job_id: null, planned_at: iso(now - 7_200_000), restart_at: iso(now - 7_200_000),
    deadline: iso(now + 26 * 3_600_000), postpones_used: 1, postpones_max: 3, failed_at: iso(now - 7_198_000), error_code: 1,
    error: 'Failed to reboot system via logind: Access denied' })).ok()).toBeTruthy();
  await page.reload({ waitUntil: 'domcontentloaded' });
  const failed = page.getByTestId('restart-failed').first();
  await expect(failed).toContainText(`Restart failed on ${hostname} at`);
  await expect(failed).toContainText(': Failed to reboot system via logind: Access denied');
  await page.screenshot({ path: `screenshots/node-linux-restart-failed-${scheme}.png` });

  // withdrawn by a cancel job: gone
  expect((await report({ state: 'cancelled', job_id: null, reason: 'cancelled on the server' })).ok()).toBeTruthy();
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('device-notifications-node')).toBeVisible();
  await expect(page.getByTestId('restart-failed')).toHaveCount(0);
  await expect(page.getByTestId('restart-postponed')).toHaveCount(0);
});
}
