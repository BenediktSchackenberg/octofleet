import { answerConfirm, noNativeDialogs } from './helpers';
import { test, expect } from '@playwright/test';

for (const managed of [false, true]) {
  test(`retention: ${managed ? 'fresh install saves normally' : 'upgrade needs confirmed activation'}`, async ({ page }) => {
    let item = {
      category: 'security_events', table: 'events_normalized', keep_days: 30,
      compress_after_days: 7, legal_hold: false, management_enabled: managed,
      default_keep_days: 30, default_compress_after_days: 7, applied: managed,
      size_bytes: 0, oldest: null, jobs: [],
    };
    const writes: Record<string, unknown>[] = [];
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    await page.route('**/api/v1/retention**', async route => {
      if (route.request().method() === 'PUT') {
        const body = route.request().postDataJSON();
        writes.push(body);
        item = { ...item, ...body, applied: true };
        await route.fulfill({ json: item });
      } else {
        await route.fulfill({ json: { retention: [item] } });
      }
    });
    await page.goto('/settings/retention');
    const keep = page.locator('input[type="number"]').first();
    await expect(keep).toHaveValue('30');
    if (!managed) {
      await expect(page.getByText(/Upgrade protection:/)).toBeVisible();
      await expect(page.getByRole('button', { name: 'Legal hold off' })).toBeDisabled();
      noNativeDialogs(page);
      await page.getByRole('button', { name: 'Activate retention', exact: true }).click();
      await answerConfirm(page, 'retention-activate-confirm', false, 'Activate retention for');
      expect(writes).toHaveLength(0);
    } else {
      await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeDisabled();
    }
    await keep.fill('60');
    await page.getByRole('button', { name: managed ? 'Save' : 'Activate retention', exact: true }).click();
    if (!managed) await answerConfirm(page, 'retention-activate-confirm', true, 'Activate retention for');
    await expect.poll(() => writes.length).toBe(1);
    expect(writes[0]).toMatchObject({ keep_days: 60, compress_after_days: 7, management_enabled: true });
    await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeDisabled();
    await expect(page.getByText(/Upgrade protection:/)).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Legal hold off' })).toBeEnabled();
  });
}

// One table, one row per data type: the Windows event log (kind "rows") has no compression, its last
// cleanup is in the row; a keep time the server would refuse is named in the row and cannot be saved.
test('retention: one table, event log without compression, invalid values not saved', async ({ page }) => {
  const items = [
    {
      category: 'security_events', table: 'events_normalized', keep_days: 30,
      compress_after_days: 7, legal_hold: false, management_enabled: true,
      default_keep_days: 30, default_compress_after_days: 7, applied: true,
      size_bytes: 3 * 1024 ** 3, oldest: '2026-11-01T00:00:00Z', chunks: 30, compressed_chunks: 23, jobs: [],
    },
    {
      category: 'windows_event_log', table: 'eventlog_entries', keep_days: 90,
      compress_after_days: null, legal_hold: false, management_enabled: true,
      default_keep_days: 90, default_compress_after_days: null, applied: true, kind: 'rows',
      size_bytes: 445 * 1024 ** 2, oldest: '2026-09-01T00:00:00Z', jobs: [], index_ready: true,
      last_purge_at: '2026-11-30T03:00:00Z', last_purge_deleted: 2000000,
    },
  ];
  const writes: Record<string, unknown>[] = [];
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.route('**/api/v1/retention**', async route => {
    if (route.request().method() === 'PUT') { writes.push(route.request().postDataJSON()); await route.fulfill({ json: items[0] }); }
    else await route.fulfill({ json: { retention: items } });
  });
  await page.goto('/settings/retention');
  await expect(page.getByRole('table')).toHaveCount(1);
  const events = page.getByTestId('retention-row-security_events');
  const eventLog = page.getByTestId('retention-row-windows_event_log');
  await expect(events).toContainText('23 of 30 chunks compressed');
  await expect(eventLog).toContainText('Not compressed');
  await expect(eventLog.getByTestId('retention-last-purge')).toContainText('2,000,000 deleted');
  await expect(eventLog.getByRole('checkbox')).toHaveCount(0);

  // compress after must stay below keep, keep within 1..3650 - the row says so and Save stays off
  const keep = page.getByLabel('Keep Security Events (days)');
  await keep.fill('5');
  await expect(events.getByRole('alert')).toHaveText(/fewer days than Keep/);
  await expect(events.getByRole('button', { name: 'Save', exact: true })).toBeDisabled();
  await keep.fill('4000');
  await expect(events.getByRole('alert')).toHaveText(/from 1 to 3,650/);
  await keep.fill('60');
  await expect(events.getByRole('alert')).toHaveCount(0);
  await events.getByRole('button', { name: 'Save', exact: true }).click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0]).toMatchObject({ keep_days: 60, compress_after_days: 7 });
});
