import { test, expect, type Route } from '@playwright/test';

// The Alerts page (docs/UI-STYLE.md): tables, the node in its own column linked by UUID, long messages wrap.

const user = { id: 'review-user', username: 'review', is_active: true, is_superuser: true, roles: ['admin'] };
const json = (route: Route, body: unknown) => route.fulfill({ json: body });
const node = '00000000-0000-0000-0000-0000000000a1';
const entry = (n: number, body: object) => ({ id: `00000000-0000-0000-0000-0000000000b${n}`, rule_name: null, channel_name: null,
  status: 'sent', error_message: null, created_at: '2026-12-20T10:05:33Z', node_uuid: null, node_name: null, ...body });
const long = 'Fix source behind: Example App on srv-05 - winget offers nothing newer than 158.0.8127.109; the CVEs need 159.0.8154.58. '
  + 'Auto-Fix skipped 5 times; 113 finding(s) stay open. '.repeat(4);
let channels: object[] = [];

test.beforeEach(async ({ page }) => {
  channels = [{ id: 'c1', name: '#alerts', channel_type: 'discord', config: {}, enabled: true, created_at: '2026-12-01T10:00:00Z' }];
  await page.addInitScript((account) => {
    localStorage.setItem('token', 'synthetic-review-token');
    localStorage.setItem('user', JSON.stringify(account));
    localStorage.setItem('locale', 'en');
  }, user);
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/auth/me')) return json(route, user);
    if (path.endsWith('/auth/permissions')) return json(route, { permissions: ['*'] });
    if (path.endsWith('/alert-channels')) return json(route, channels);
    if (path.endsWith('/alert-rules')) return json(route, channels.length === 0 ? [] : [{ id: 'r1', name: 'Exploited CVEs', event_type: 'vulnerability_kev',
      channel_id: 'c1', channel_name: '#alerts', cooldown_minutes: 15, enabled: true, condition: { min_nodes: 5 } }]);
    if (path.endsWith('/alert-history')) return json(route, [
      entry(1, { event_type: 'remediation_fix_source_behind', event_data: { message: long, hostname: 'old-name' }, node_uuid: node, node_name: 'srv-05' }),
      entry(2, { event_type: 'agent_lost', event_data: { message: 'Agent lost: srv-06', hostname: 'srv-06', bell: true } }),
      entry(3, { event_type: 'cluster_run_stopped', event_data: { message: 'Run stopped' }, rule_name: 'Runs', channel_name: '#alerts',
        status: 'failed', error_message: 'Webhook request failed' }),
    ]);
    return json(route, {});
  });
});

test('the history has the node in a column of its own, linked by UUID, and wraps long messages', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto('/alerts');
  const rows = page.getByTestId('alert-history').locator('tbody tr');
  await expect(rows).toHaveCount(3);
  const first = rows.nth(0);
  await expect(first.getByTestId('alert-history-node').getByRole('link', { name: 'srv-05' })).toHaveAttribute('href', `/nodes/${node}`);
  await expect(first.getByTestId('alert-history-remediation_fix_source_behind')).toContainText(long.trim());
  await expect(first.getByTestId('alert-history-remediation_fix_source_behind').getByRole('link')).toHaveCount(0);
  await expect(first).toContainText('Sent');
  // a node that is gone keeps its name, without a link; an alert no rule sent was in the bell only
  await expect(rows.nth(1).getByTestId('alert-history-node')).toHaveText('srv-06');
  await expect(rows.nth(1).getByRole('link')).toHaveCount(0);
  await expect(rows.nth(1)).toContainText('Bell only');
  await expect(rows.nth(2).getByTestId('alert-history-node')).toHaveText('-');
  await expect(rows.nth(2)).toContainText('Webhook request failed');
  const box = page.getByTestId('alert-history').locator('[data-slot="table-container"]');
  expect(await box.evaluate((e) => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(0);
});

test('channels and rules are tables; without a channel the rules say what comes first', async ({ page }) => {
  await page.goto('/alerts');
  await expect(page.getByTestId('alert-channels').getByRole('row', { name: /#alerts/ })).toContainText('Active');
  await expect(page.getByTestId('alert-rules').getByRole('row', { name: /Exploited CVEs/ })).toContainText('at least 5 nodes');
  await page.getByTestId('alert-rules').getByRole('button', { name: 'Add rule' }).click();
  await page.getByLabel('Event').selectOption('vulnerability_coverage_drop');
  await expect(page.getByTestId('rule-threshold')).toBeVisible();

  channels = [];
  await page.reload();
  await expect(page.getByTestId('alert-rules')).toContainText('add a channel first');
  await expect(page.getByRole('button', { name: 'Add rule' })).toHaveCount(0);
});
