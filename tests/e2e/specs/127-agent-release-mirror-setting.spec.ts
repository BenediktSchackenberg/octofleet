import { test, expect, type Page } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Admin -> Agents -> release section: the mirror's switch and interval (system_settings, no restart), "Check
// now" disabled with the reason while the mirror is off, and the status line while GitHub is not reachable.
// The CI stack runs with AGENT_RELEASE_MIRROR=off (a hard off): the switch is disabled with the reason, and
// the stored interval still shows. The switch's own flow uses a fixture of the status (the hard off keeps the
// real one disabled); the API tests cover the backend.

async function english(page: Page) {
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
}

const SERVED = {
  zip: { version: '0.9.6', source: 'admin', since: '2026-11-30T10:00:00Z' },
  msi: { version: '0.9.9', source: 'mirror', since: '2026-12-09T20:22:43Z' },
  linux: { version: '0.5.5-linux', since: '2026-11-30T10:00:00Z' },
};

function fixture(enabled: boolean, interval: number, mirror: object = {}) {
  return {
    enabled, env_off: false, setting: { enabled, interval_hours: interval }, interval_hours_choices: [1, 6, 24, 168],
    repository: 'BenediktSchackenberg/octofleet', publisher: 'CN=Open Source Developer Jan-Benedikt Schackenberg',
    served: SERVED,
    mirror: { checked_at: '2026-12-09T20:22:29Z', succeeded_at: '2026-12-09T20:22:29Z', running: false, error: null,
              notes: null, retry_after: null, failing_since: null, failed_checks: 0,
              next_check_at: enabled ? '2026-12-09T21:22:29Z' : null,
              held: [{ package: 'msi', version: '0.9.9', file: 'OctofleetAgent-v0.9.9.msi', size: 84979712 }], ...mirror },
    github: { version: '0.9.9', published_at: '2026-12-09T19:30:02Z', newer_than_served: [] },
  };
}

test('switch off and on: "Check now" disabled with the reason while off', async ({ page }) => {
  let state = { enabled: true, interval: 1 };
  const puts: object[] = [];
  await page.route('**/api/v1/admin/agent-releases', (route) => route.fulfill({ json: fixture(state.enabled, state.interval) }));
  await page.route('**/api/v1/admin/agent-releases/setting', async (route) => {
    const body = route.request().postDataJSON();
    puts.push(body);
    state = { enabled: body.enabled ?? state.enabled, interval: body.interval_hours ?? state.interval };
    route.fulfill({ json: { status: fixture(state.enabled, state.interval) } });
  });
  await english(page);
  await page.goto('/admin/agents', { waitUntil: 'domcontentloaded' });
  const section = page.getByTestId('agent-releases');
  const toggle = section.getByTestId('agent-mirror-switch');
  const checkNow = section.getByRole('button', { name: 'Check now' });
  await expect(toggle).toHaveAttribute('aria-checked', 'true');
  await expect(checkNow).toBeEnabled();
  await expect(section).toContainText('next check');

  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-checked', 'false');
  await expect(section.getByTestId('agent-mirror-off')).toHaveText('Off - serving the packages already downloaded (Windows MSI 0.9.9)');
  await expect(checkNow).toBeDisabled();
  await expect(section.getByTestId('agent-mirror-check-reason')).toHaveText('The mirror is off - turn it on to check GitHub.');
  await expect(section).not.toContainText('next check');

  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-checked', 'true');
  await expect(checkNow).toBeEnabled();
  await expect(section.getByTestId('agent-mirror-check-reason')).toHaveCount(0);
  expect(puts).toEqual([{ enabled: false }, { enabled: true }]);
});

test('interval: the choice is sent and shown after a reload', async ({ page }) => {
  let interval = 1;
  await page.route('**/api/v1/admin/agent-releases', (route) => route.fulfill({ json: fixture(true, interval) }));
  await page.route('**/api/v1/admin/agent-releases/setting', async (route) => {
    interval = route.request().postDataJSON().interval_hours;
    route.fulfill({ json: { status: fixture(true, interval) } });
  });
  await english(page);
  await page.goto('/admin/agents', { waitUntil: 'domcontentloaded' });
  const select = page.getByTestId('agent-mirror-interval');
  await expect(select.locator('option')).toHaveText(['every hour', 'every 6 hours', 'daily', 'weekly']);
  await select.selectOption({ label: 'weekly' });
  await expect.poll(() => interval).toBe(168);
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('agent-mirror-interval')).toHaveValue('168');
});

test('GitHub not reachable: since when, how many checks failed, the next try', async ({ page }) => {
  await page.route('**/api/v1/admin/agent-releases', (route) => route.fulfill({ json: fixture(true, 1, {
    checked_at: '2026-12-09T11:45:00Z', succeeded_at: null, failing_since: '2026-12-09T10:00:00Z', failed_checks: 4,
    next_check_at: '2026-12-09T12:45:00Z',
    error: 'GitHub not reachable: ConnectError: [Errno -3] Temporary failure in name resolution' }) }));
  await english(page);
  await page.goto('/admin/agents', { waitUntil: 'domcontentloaded' });
  const line = page.getByTestId('agent-mirror-unreachable');
  await expect(line).toHaveText(/^GitHub not reachable since .+ \(4 failed checks\), next try .+$/);
  await expect(line).toHaveAttribute('title', /Temporary failure in name resolution/);
});

test('the server\'s hard off (AGENT_RELEASE_MIRROR=off): switch disabled, stored interval shown', async ({ page, request }) => {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  // the setting can be stored while the server has the mirror off; it applies once the server allows it
  try {
    const put = await request.put(`${API_URL}/api/v1/admin/agent-releases/setting`, { headers, data: { interval_hours: 24 } });
    expect(put.ok()).toBeTruthy();
    expect((await put.json()).active).toBe(false);
    await english(page);
    await page.goto('/admin/agents', { waitUntil: 'domcontentloaded' });
    const section = page.getByTestId('agent-releases');
    const toggle = section.getByTestId('agent-mirror-switch');
    await expect(toggle).toBeDisabled();
    await expect(toggle).toHaveAttribute('aria-checked', 'false');
    await expect(section.getByTestId('agent-mirror-off')).toHaveText('Turned off by the server configuration (AGENT_RELEASE_MIRROR=off)');
    await expect(section.getByTestId('agent-mirror-interval')).toHaveValue('24');
    await expect(section.getByTestId('agent-mirror-interval')).toBeDisabled();
    await expect(section.getByRole('button', { name: 'Check now' })).toBeDisabled();
    await expect(section.getByTestId('agent-mirror-check-reason')).toHaveText('Turned off by the server configuration (AGENT_RELEASE_MIRROR=off).');
  } finally {
    await request.put(`${API_URL}/api/v1/admin/agent-releases/setting`, { headers, data: { enabled: true, interval_hours: 1 } });
  }
});
