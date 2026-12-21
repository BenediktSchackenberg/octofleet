import { test, expect, type Route } from '@playwright/test';

// Settings > Discovery > Active Directory, AD through a domain-joined agent (#610): the node picker searches on the server (at most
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
    if (path.endsWith('/discovery/trusted-certificates')) return json(route, { certificates: [] });
    if (path.endsWith('/discovery/status')) return json(route, { methods: [] });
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

  await page.goto('/settings/discovery/ad');
  // the agent card comes first, the LDAPS card (optional) after it
  const block = page.getByTestId('discovery-ad-agent');
  await expect(block.getByRole('heading', { level: 2 })).toHaveText('Through a domain-joined agent · recommended');
  const top = async (id: string) => (await page.getByTestId(id).boundingBox())!.y;
  expect(await top('discovery-ad-agent')).toBeLessThan(await top('discovery-ad-sources'));
  await expect(page.getByTestId('discovery-ad-sources').getByText('ldaps.contoso.test')).toBeVisible();
  await expect(page.getByTestId('discovery-ad-sources').getByText('contoso.test', { exact: true })).toHaveCount(0);

  // the source row: its nodes with their roles, the last scan, the error with its kind; the LDAPS source is not here
  const row = block.getByTestId('agent-source-a1');
  await expect(row.getByText(/^ws-a · first · online$/)).toBeVisible();
  await expect(row.getByText(/^ws-b · fallback · offline$/)).toBeVisible();
  await expect(row.getByText(/Changes only, 12 computers/)).toBeVisible();
  await expect(row.getByRole('status')).toContainText('Kerberos failed: Kerberos authentication with the computer account failed');
  await expect(block.getByText('ldaps.contoso.test')).toHaveCount(0);

  // the form stays closed until "New source"; it has no account, password or DC field
  await expect(page.getByTestId('agent-source-form')).toHaveCount(0);
  await block.getByTestId('agent-source-add').click();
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

// Round 2: Preview without saving (a fake agent answer), the failover text on the row, and the delete confirmation
// that says how many discovered entries go with the source (both modes).
async function settingsPage(page: import('@playwright/test').Page, handle: (path: string, route: Route) => Promise<boolean>) {
  await page.addInitScript((account) => {
    localStorage.setItem('token', 'synthetic-token');
    localStorage.setItem('user', JSON.stringify(account));
    localStorage.setItem('locale', 'en');
  }, user);
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (await handle(path, route)) return;
    if (path.endsWith('/auth/me')) return json(route, user);
    if (path.endsWith('/auth/permissions')) return json(route, { permissions: ['*'] });
    if (path.endsWith('/discovery/credentials')) return json(route, { credentials: [] });
    if (path.endsWith('/discovery/sources')) return json(route, { sources: [agentSource, ldapSource] });
    if (path.endsWith('/discovery/trusted-certificates')) return json(route, { certificates: [] });  // the LDAPS card of the same page
    if (path.endsWith('/discovery/status')) return json(route, { methods: [] });
    if (path.endsWith('/discovery/agent-nodes')) return json(route, { nodes: candidates, matched: 3 });
    if (path.endsWith('/alerts') || path.endsWith('/alert-history')) return json(route, []);
    if (path.endsWith('/groups')) return json(route, { groups: [] });
    if (path.endsWith('/discovery/neighbor-groups')) return json(route, { groupIds: [] });
    if (path.endsWith('/discovery/probes')) return json(route, { enabled: false, jobs: [] });
    if (path.endsWith('/client-push/settings')) return json(route, { enabled: false });
    return json(route, {});
  });
  await page.goto('/settings/discovery/ad');  // the AD sources have their own page
}

const status = (extra: object) => ({ sources: [{
  id: 'a1', nodes: [{ id: 'n1', hostname: 'ws-a', position: 1, online: true }, { id: 'n2', hostname: 'ws-b', position: 2, online: true }],
  scanningNode: null, cursorDc: 'dc1.contoso.test', cursorUsn: 41234, lastNode: 'ws-a', lastDc: 'dc1.contoso.test',
  lastFull: true, lastObjects: 12, lastBatches: 1, lastDurationMs: 840, errorKind: null, errorCode: null, failover: null, ...extra,
}] });

test('agent-mode preview: runs on the first online node without saving, waiting text, count, DC and rows', async ({ page }) => {
  const asked: unknown[] = [];
  let reads = 0;
  await settingsPage(page, async (path, route) => {
    if (path.endsWith('/discovery/agent-sources/preview') && route.request().method() === 'POST') {
      asked.push(route.request().postDataJSON());
      await json(route, { id: 'p1', node: 'ws-a', pollSeconds: 60, expiresInSeconds: 120 }, 202);
      return true;
    }
    if (path.endsWith('/discovery/agent-sources/preview/p1')) {
      reads++;
      await json(route, reads < 2 ? { status: 'waiting', node: 'ws-a', pollSeconds: 60 } : {
        status: 'done', node: 'ws-a', count: 1234, countComplete: true, dc: 'dc1.contoso.test',
        rows: [{ name: 'PC-00001', dnsHostName: 'pc-00001.contoso.test', operatingSystem: 'Windows 11 Enterprise',
                 distinguishedName: 'CN=PC-00001,OU=Workstations,DC=contoso,DC=test' }],
      });
      return true;
    }
    if (path.endsWith('/discovery/agent-sources') && route.request().method() === 'GET') { await json(route, status({})); return true; }
    return false;
  });
  await page.getByTestId('agent-source-add').click();  // the form opens from "New source"
  const form = page.getByTestId('agent-source-form');
  const start = form.getByTestId('agent-preview-start');
  await expect(start).toBeDisabled();  // nodes and a base DN first
  await form.getByTestId('agent-node-option').filter({ hasText: 'ws-a' }).click();
  await form.getByLabel(/^Base DNs/).fill('OU=Workstations,DC=contoso,DC=test');
  await form.getByLabel(/LDAP filter/).fill('(operatingSystem=Windows*)');
  await start.click();
  const answer = form.getByTestId('agent-preview-answer');
  await expect(answer).toHaveText('Waiting for ws-a - it is woken now; without the long-poll it asks every 60 s');
  await expect(start).toBeDisabled();  // one open preview at a time
  await expect(answer).toContainText('Computers found: 1234', { timeout: 10_000 });
  await expect(answer).toContainText('dc1.contoso.test answered, through ws-a');
  await expect(answer.getByRole('row').filter({ hasText: 'PC-00001' })).toContainText('pc-00001.contoso.test');
  await expect(answer).toContainText('The first 1 are shown.');
  await expect(start).toBeEnabled();
  expect(asked).toEqual([{ sourceId: null, nodeIds: ['n1'], baseDns: ['OU=Workstations,DC=contoso,DC=test'],
                           searchScope: 'subtree', ldapFilter: '(operatingSystem=Windows*)' }]);
});

test('agent-mode preview: a refusal and an expired request say why', async ({ page }) => {
  let posts = 0;
  await settingsPage(page, async (path, route) => {
    if (path.endsWith('/discovery/agent-sources/preview') && route.request().method() === 'POST') {
      posts++;
      if (posts === 1) await json(route, { detail: 'None of the chosen nodes is online (ws-b); a preview needs one that is' }, 409);
      else await json(route, { id: 'p2', node: 'ws-b', pollSeconds: 900, expiresInSeconds: 120 }, 202);
      return true;
    }
    if (path.endsWith('/discovery/agent-sources/preview/p2')) { await json(route, { status: 'expired', node: 'ws-b', running: false, seconds: 120 }); return true; }
    if (path.endsWith('/discovery/agent-sources') && route.request().method() === 'GET') { await json(route, status({})); return true; }
    return false;
  });
  await page.getByTestId('agent-source-add').click();  // the form opens from "New source"
  const form = page.getByTestId('agent-source-form');
  await form.getByTestId('agent-node-option').filter({ hasText: 'ws-b' }).click();
  await form.getByLabel(/^Base DNs/).fill('OU=Workstations,DC=contoso,DC=test');
  await form.getByTestId('agent-preview-start').click();
  const answer = form.getByTestId('agent-preview-answer');
  await expect(answer).toHaveText('Preview failed: None of the chosen nodes is online (ws-b); a preview needs one that is');
  await form.getByTestId('agent-preview-start').click();
  await expect(answer).toHaveText('ws-b did not answer within 120 s. Is its agent running and up to date?', { timeout: 10_000 });
});

test('failover on the row: running on the fallback, why the first node failed', async ({ page }) => {
  await settingsPage(page, async (path, route) => {
    if (path.endsWith('/discovery/agent-sources') && route.request().method() === 'GET') {
      await json(route, status({ scanningNode: 'ws-b', failover: { node: 'ws-b', from: 'ws-a', since: '2026-12-20T08:00:00Z', retryAt: null,
        reason: 'Kerberos authentication with the computer account failed: SEC_E_TIME_SKEW (0x80090324)' } }));
      return true;
    }
    return false;
  });
  const row = page.getByTestId('agent-source-a1');
  await expect(row.getByTestId('agent-failover')).toHaveText(
    'Running on ws-b: ws-a failed - Kerberos authentication with the computer account failed: SEC_E_TIME_SKEW (0x80090324)');
  await expect(row.getByText('Scanning on ws-b')).toHaveCount(0);
});

test('deleting a source says how many discovered entries go with it (agent and LDAPS)', async ({ page }) => {
  const deleted: string[] = [];
  await settingsPage(page, async (path, route) => {
    if (path.endsWith('/delete-impact')) {
      await json(route, path.includes('/a1/') ? { remove: 7, keep: 2 } : { remove: 0, keep: 5 });
      return true;
    }
    if (route.request().method() === 'DELETE') { deleted.push(path); await json(route, { status: 'deleted', removed: 7, kept: 2 }); return true; }
    if (path.endsWith('/discovery/agent-sources') && route.request().method() === 'GET') { await json(route, status({})); return true; }
    return false;
  });
  await page.getByTestId('agent-source-a1').getByTestId('agent-source-delete').click();
  const dialog = page.getByTestId('delete-source-dialog');
  await expect(dialog.getByRole('heading')).toHaveText('Delete contoso.test?');
  await expect(dialog).toContainText('Discovered entries removed (found only by this source): 7. Entries that stay '
    + '(also found by another source or method, only the link to this source goes): 2.');
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(dialog).toHaveCount(0);
  expect(deleted).toEqual([]);
  await page.getByTestId('agent-source-a1').getByTestId('agent-source-delete').click();
  await page.getByTestId('delete-source-confirm').click();
  await expect.poll(() => deleted).toEqual(['/api/v1/discovery/sources/a1']);
  // the LDAPS source the same way
  await page.getByRole('button', { name: 'Delete ldaps.contoso.test' }).click();  // an icon button with its label
  await expect(page.getByTestId('delete-source-dialog')).toContainText('Discovered entries removed (found only by this source): 0.');
});
