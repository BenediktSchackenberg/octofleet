import { test, expect, type Route } from '@playwright/test';

// Settings > Discovery, AD through a domain-joined agent (#610): the node picker searches on the server (at most
// 50 per answer), the form has no account or password field, saving sends only nodes and query settings, and the
// source row shows its nodes, the last scan and a readable error. Every API answer is a fixture.

const user = { id: 'disco-user', username: 'admin', is_active: true, is_superuser: true, roles: ['admin'] };
const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, json: body });
const agentSource = {
  id: 'a1', name: 'contoso.test', mode: 'agent', host: null, base_dns: ['OU=Workstations,DC=contoso,DC=test'],
  enabled: true, search_scope: 'subtree', ldap_filter: null, schedule_minutes: 60, stale_days: 90,
  last_run_at: '2026-12-20T08:00:00Z', running: false,
  last_error: 'Kerberos authentication with the computer account failed (node ws-a, DC dc1.contoso.test): SEC_E_TIME_SKEW (0x80090324)',
};
const ldapSource = { ...agentSource, id: 'l1', name: 'ldaps.contoso.test', mode: 'ldap', host: 'dc1.contoso.test', last_error: null };
const candidates = [
  { id: 'n1', nodeId: 'WS-A', hostname: 'ws-a', domain: 'contoso.test', online: true },
  { id: 'n2', nodeId: 'WS-B', hostname: 'ws-b', domain: 'contoso.test', online: false },
  { id: 'n3', nodeId: 'WS-C', hostname: 'ws-c', domain: 'contoso.test', online: true },
];

test('agent-mode AD source: server-side node search, no password fields, readable status', async ({ page }) => {
  const searches: URLSearchParams[] = [];
  const created: unknown[] = [];
  await page.addInitScript((account) => {
    localStorage.setItem('token', 'synthetic-token');
    localStorage.setItem('user', JSON.stringify(account));
    localStorage.setItem('locale', 'en');
  }, user);
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path.endsWith('/auth/me')) return json(route, user);
    if (path.endsWith('/auth/permissions')) return json(route, { permissions: ['*'] });
    if (path.endsWith('/discovery/credentials')) return json(route, { credentials: [] });
    if (path.endsWith('/discovery/sources')) return json(route, { sources: [agentSource, ldapSource] });
    if (path.endsWith('/discovery/agent-sources') && route.request().method() === 'POST') {
      created.push(route.request().postDataJSON());
      return json(route, { id: 'a2' }, 201);
    }
    if (path.endsWith('/discovery/agent-sources')) return json(route, { sources: [{
      id: 'a1', nodes: [{ id: 'n1', hostname: 'ws-a', position: 1, online: true }, { id: 'n2', hostname: 'ws-b', position: 2, online: false }],
      scanningNode: null, cursorDc: 'dc1.contoso.test', cursorUsn: 41234, lastNode: 'ws-a', lastDc: 'dc1.contoso.test',
      lastFull: false, lastObjects: 12, lastBatches: 1, lastDurationMs: 840, errorKind: 'kerberos_failed', errorCode: 'SEC_E_TIME_SKEW (0x80090324)',
    }] });
    if (path.endsWith('/discovery/agent-nodes')) {
      searches.push(url.searchParams);
      const q = (url.searchParams.get('q') ?? '').toLowerCase();
      const hits = candidates.filter(c => c.hostname.includes(q));
      return json(route, { nodes: hits, matched: q ? hits.length : 120 });
    }
    if (path.endsWith('/alerts') || path.endsWith('/alert-history')) return json(route, []);
    if (path.endsWith('/groups')) return json(route, { groups: [] });
    if (path.endsWith('/discovery/neighbor-groups')) return json(route, { groupIds: [] });
    if (path.endsWith('/discovery/probes')) return json(route, { enabled: false, jobs: [] });
    if (path.endsWith('/client-push/settings')) return json(route, { enabled: false });
    return json(route, {});
  });

  await page.goto('/settings/discovery');
  const block = page.getByTestId('agent-sources');
  await expect(block.getByText('Through a domain-joined agent')).toBeVisible();

  // the source row: its nodes with their roles, the last scan, the error with its kind; the LDAPS source is not here
  const row = block.getByTestId('agent-source-a1');
  await expect(row.getByText(/^ws-a · first · online$/)).toBeVisible();
  await expect(row.getByText(/^ws-b · fallback · offline$/)).toBeVisible();
  await expect(row.getByText(/Changes only, 12 computers/)).toBeVisible();
  await expect(row.getByRole('status')).toContainText('Kerberos failed: Kerberos authentication with the computer account failed');
  await expect(block.getByText('ldaps.contoso.test')).toHaveCount(0);

  // the form: no account, password or DC field
  const form = page.getByTestId('agent-source-form');
  await expect(form.locator('input[type=password]')).toHaveCount(0);
  await expect(form.getByLabel(/password|account|domain controller/i)).toHaveCount(0);

  // the node search asks the server, at most 50 per answer, and says when there are more
  await expect(form.getByText('3 of 120 shown - refine the search')).toBeVisible();
  await form.getByTestId('agent-node-search').fill('ws-');
  await expect.poll(() => searches.at(-1)?.get('q')).toBe('ws-');
  expect(searches.every(s => Number(s.get('limit')) <= 50)).toBe(true);

  // two nodes at most: the first scans, the second is the fallback; then the search is gone
  await form.getByTestId('agent-node-option').filter({ hasText: 'ws-a' }).click();
  await form.getByTestId('agent-node-option').filter({ hasText: 'ws-b' }).click();
  await expect(form.getByTestId('agent-node-picked')).toHaveCount(2);
  await expect(form.getByTestId('agent-node-picked').nth(1)).toContainText('fallback');
  await expect(form.getByTestId('agent-node-search')).toHaveCount(0);

  await form.getByLabel(/^Name/).fill('contoso.test (2)');
  await form.getByLabel(/^Base DNs/).fill('OU=Servers,DC=contoso,DC=test');
  await form.getByTestId('agent-source-save').click();
  await expect.poll(() => created.length).toBe(1);
  expect(created[0]).toEqual({
    name: 'contoso.test (2)', nodeIds: ['n1', 'n2'], baseDns: ['OU=Servers,DC=contoso,DC=test'], ldapFilter: null,
    searchScope: 'subtree', scheduleMinutes: 60, staleDays: 90, enabled: false,
  });
});
