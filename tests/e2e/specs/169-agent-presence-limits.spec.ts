import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Settings -> Discovery -> Client push -> Agents removed or lost (user 2026-12-20): one limit for servers, one for
// workstations, exceptions per group. The settings sit above the long installations list, a saved limit comes back
// from the API, a group exception is added and removed, and the settings are put back as they were.
test('agent presence: limits per kind and per group', async ({ page, request }) => {
  const headers = await getAuthHeaders();
  const before = await (await request.get(`${API_URL}/api/v1/discovery/agent-presence`, { headers })).json();
  const name = `e2e-presence-${Date.now()}`;
  const group = (await (await request.post(`${API_URL}/api/v1/groups`, { headers, data: { name } })).json()).group;
  try {
    await page.goto('/', { waitUntil: 'domcontentloaded' });
    await page.evaluate(() => localStorage.setItem('locale', 'en'));
    await page.goto('/settings/discovery/push', { waitUntil: 'domcontentloaded' });
    const card = page.getByTestId('discovery-agent-presence');
    await expect(card).toBeVisible();
    // above the installations list
    const presenceTop = (await page.getByTestId('discovery-push-presence').boundingBox())!.y;
    const jobsTop = (await page.getByTestId('discovery-push-jobs').boundingBox())!.y;
    expect(presenceTop).toBeLessThan(jobsTop);

    await expect(card).toContainText('Servers');
    await expect(card).toContainText('Workstations');
    const workstations = page.getByTestId('discovery-agent-presence-workstations').getByRole('spinbutton');
    await workstations.fill('21');
    await page.getByTestId('discovery-agent-presence-save').click();
    await expect(card).toContainText('Saved');
    const saved = await (await request.get(`${API_URL}/api/v1/discovery/agent-presence`, { headers })).json();
    expect(saved.lostDaysWorkstation).toBe(21);
    expect(saved.lostDays).toBe(before.lostDays);

    // an exception for the new group: Off
    const add = page.getByTestId('discovery-agent-presence-add');
    // a search, not a dropdown: hundreds of groups (user 2026-12-20)
    await add.getByPlaceholder('Search a group').fill(name);
    await add.getByPlaceholder('Search a group').press('Enter');
    await expect(add).toContainText(name);
    await add.getByRole('checkbox').check();
    await add.getByRole('button', { name: 'Add exception' }).click();
    const rule = page.getByTestId(`discovery-agent-presence-rule-${group.id}`);
    await expect(rule).toContainText(name);
    await expect(rule).toContainText('Off');
    await expect(rule).toContainText('0 nodes');
    await rule.getByRole('button', { name: 'Remove' }).click();
    await expect(rule).toHaveCount(0);
  } finally {
    await request.put(`${API_URL}/api/v1/discovery/agent-presence`, { headers, data: {
      lostDays: before.lostDays, lostDaysWorkstation: before.lostDaysWorkstation, notifyBell: before.notifyBell } });
    await request.delete(`${API_URL}/api/v1/discovery/agent-presence/groups/${group.id}`, { headers });
    await request.delete(`${API_URL}/api/v1/groups/${group.id}`, { headers });
  }
});
