import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders, runAlone } from './helpers';

// not while spec 146 has Settings -> Failover clusters Off (the cluster pages say "turned off" then)
runAlone('failover-clusters');

// Failover clusters, read-only: Fleet -> Clusters lists a cluster two nodes reported, its page shows nodes, roles
// with the preferred-owner mark, CSVs and the S2D health (a node's disks in maintenance, a repair job), an unknown
// part says so; the node page's cluster line links to it. No action buttons. Light and dark.
for (const scheme of ['light', 'dark'] as const) {
test(`failover clusters: list, cluster page, link from the node page (${scheme})`, async ({ page, request }) => {
  const tag = `${scheme}-${Date.now()}`;
  const name = `E2E-S2D-${tag}`;
  const clusterId = crypto.randomUUID();
  const [n1, n2, n3] = ['a', 'b', 'c'].map((x) => `e2e-s2${x}-${tag}`);
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const parts = {
    nodes: { ok: true, ms: 12, items: [
      { name: n1, state: 0, stateName: 'Up' }, { name: n2, state: 0, stateName: 'Up' },
      { name: n3, state: 2, stateName: 'Paused', drain: 2, drainName: 'Completed', drainTarget: n1 }] },
    roles: { ok: true, ms: 30, items: [
      { name: 'FS-DATA', type: 100, typeName: 'File server', isCore: false, state: 0, stateName: 'Online', ownerNode: n2,
        preferredOwners: [n1, n2], autoFailback: true, failbackWindowStart: 22, failbackWindowEnd: 5, priority: 3000,
        antiAffinityClassNames: [], resources: [{ name: 'FS-DATA', type: 'Network Name', state: 2, stateName: 'Online' },
                                                { name: 'File Server (\\\\FS-DATA)', type: 'File Server', state: 2, stateName: 'Online' }] },
      { name: 'VM01', type: 111, typeName: 'Virtual machine', isCore: false, state: 0, stateName: 'Online', ownerNode: n1,
        preferredOwners: [n1], autoFailback: false, failbackWindowStart: -1, failbackWindowEnd: -1, priority: 2000,
        antiAffinityClassNames: [], resources: [{ name: 'Virtual Machine VM01', type: 'Virtual Machine', state: 2, stateName: 'Online' }] },
      { name: 'Cluster Group', type: 1, typeName: 'Core cluster', isCore: true, state: 0, stateName: 'Online', ownerNode: n1,
        preferredOwners: [], autoFailback: false, antiAffinityClassNames: [], resources: [] },
      { name: 'Available Storage', type: 2, typeName: 'Available storage', isCore: true, state: 1, stateName: 'Offline', ownerNode: n1,
        preferredOwners: [], autoFailback: false, antiAffinityClassNames: [], resources: [] }] },
    csvs: { ok: false, error: 'timed out after 20 s', ms: 20000 },
    // C9-4: the codes with the names, as the agents send them (the pages decide by the codes; 53270 = 0xD016 In
    // Maintenance Mode as the lab read it, 3 Degraded)
    pools: { ok: true, ms: 400, items: [{ name: 'S2D pool', health: 1, healthName: 'Warning', operationalStatus: ['Degraded'], statusCodes: [3],
                                         readOnly: false, size: 48_000_000_000_000, allocated: 20_000_000_000_000 }] },
    virtualDisks: { ok: true, ms: 300, items: [{ name: 'Volume1', health: 1, healthName: 'Warning',
                                                 operationalStatus: ['Degraded'], statusCodes: [3], resiliency: 'Mirror', size: 4_000_000_000_000 }] },
    disks: { ok: true, ms: 900, items: [
      { name: n1, total: 4, healthy: 4, warning: 0, unhealthy: 0, unknownHealth: 0, maintenance: 0, disks: [] },
      { name: n2, total: 4, healthy: 4, warning: 0, unhealthy: 0, unknownHealth: 0, maintenance: 0, disks: [] },
      { name: n3, total: 4, healthy: 0, warning: 4, unhealthy: 0, unknownHealth: 0, maintenance: 4,
        disks: [0, 1, 2, 3].map((i) => ({ name: `Disk 2${i}`, serial: `SN-2${i}`, health: 1, healthName: 'Warning',
                                          operationalStatus: ['In Maintenance Mode'], statusCodes: [53270], maintenance: true,
                                          size: 21_474_836_480 })) }] },
    jobs: { ok: true, ms: 200, items: [{ name: 'Volume1-Repair', state: 4, stateName: 'Running', running: true, percent: 45,
                                         bytesProcessed: 100_000_000_000, bytesTotal: 220_000_000_000 }] },
    // Q1 (round 10): the Health Service's faults - PerceivedSeverity 6 holds (Critical / Error), 5 is shown only
    faults: { ok: true, ms: 150, items: [
      { name: 'Microsoft.Health.FaultType.Volume.Capacity', faultId: '{f2}', severity: 5, severityName: 'Major / Warning', blocks: false,
        reason: 'The volume is running out of available space.', description: 'Volume1', location: null, recommendedActions: ['Expand the volume.'] },
      { name: 'Microsoft.Health.FaultType.PhysicalDisk.FailedMedia', faultId: '{f1}', severity: 6, severityName: 'Critical / Error', blocks: false,
        reason: 'The physical disk has failed.', description: 'Disk 21', location: 'Slot 1', recommendedActions: ['Replace the physical disk.'] }] },
  };
  const push = async (hostname: string, readAt: string, p: object) => {
    const cluster = { member: true, state: 'member', name, nodes: [n1, n2, n3], s2d: true, error: null,
                      inventory: { id: clusterId, idSource: 'wmi', name, s2d: true, readAt, parts: p } };
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster } } })).ok()).toBeTruthy();
  };
  await push(n1, new Date(Date.now() - 600_000).toISOString(), parts);
  await push(n2, new Date(Date.now() - 60_000).toISOString(), { nodes: parts.nodes });

  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));

  // Fleet -> Clusters
  await page.goto(`/clusters?q=${encodeURIComponent(name)}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Failover clusters' })).toBeVisible();
  await expect(page.getByTestId('cluster-read-only')).toContainText('A pretend run below only says what a cluster run would do');
  const row = page.getByRole('row').filter({ hasText: name });
  await expect(row).toContainText('2 of 3 up');
  await expect(row).toContainText('1 paused');
  await expect(row).toContainText('1 not on preferred owner');
  await expect(row).toContainText('Warning');
  await expect(row).toContainText('4 disks in maintenance');
  await expect(row).toContainText('1 storage jobs running');
  await page.getByTestId('clusters-table').screenshot({ path: `screenshots/clusters-list-${scheme}.png` });

  // the cluster's page
  await expect(row.getByRole('link', { name })).toHaveAttribute('href', `/clusters/${clusterId}`);
  await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { level: 1, name })).toBeVisible();
  await expect(page.getByTestId('cluster-read-only')).toBeVisible();
  // the buttons open a node's disk list, plan a pretend run (which only reads) or a confirmed run (each change clicked
  // after its plan), the cluster's kill switch, its automatic runs (disabled before N confirmed runs), the editor of its
  // scripts and (C8-11) whether its installs go only through cluster runs (S2D: on by default) - nothing changes the
  // cluster from this page directly
  await expect(page.getByTestId('cluster-disk-toggle')).toHaveCount(3);
  await expect(page.getByTestId('cluster-run-pretend')).toHaveText('Pretend run');
  await expect(page.getByTestId('cluster-run-confirm')).toHaveText('Confirmed run');
  await expect(page.getByTestId('cluster-run-kill-cluster-on')).toHaveText('Switch on');
  await page.getByTestId('cluster-run-auto-summary').click();   // C9-5: automatic runs and scripts are expandable
  await expect(page.getByTestId('cluster-run-auto-on')).toBeDisabled();
  await expect(page.getByTestId('cluster-run-scripts-edit')).toBeVisible();
  await expect(page.getByTestId('cluster-runs-only')).toHaveAttribute('data-on', 'true');
  await expect(page.getByTestId('cluster-runs-only')).toContainText('default for Storage Spaces Direct');
  await expect(page.getByTestId('cluster-runs-only-off')).toHaveText('Allow outside runs');
  await expect(page.getByTestId('cluster-page').getByRole('button')).toHaveCount(9);

  const nodes = page.getByTestId('cluster-nodes');
  await expect(nodes.getByRole('link', { name: n1 })).toBeVisible();      // linked to its node page
  await expect(nodes.getByRole('row').filter({ hasText: n3 })).toContainText(`Paused`);
  // C9-5: nodes first with drain, disks and the last report; the update run next to them
  await expect(nodes.getByRole('row').filter({ hasText: n3 })).toContainText(`Drain: Completed → ${n1}`);
  // n1's own row (n3's row names n1 too: drained to it)
  await expect(nodes.getByRole('row').filter({ hasText: n1, hasNotText: 'Drain: Completed' }).getByTestId('cluster-node-disks')).toHaveText('4 of 4 healthy');
  await expect(page.getByTestId('cluster-overview').getByTestId('cluster-run-now')).toBeVisible();
  await expect(nodes.getByTestId('cluster-as-of')).toContainText(`read by ${n2}`);  // the newer read wins

  const roles = page.getByTestId('cluster-roles');
  const fs = roles.getByTestId('cluster-role').filter({ hasText: 'FS-DATA' });
  await expect(fs.getByTestId('cluster-off-preferred')).toContainText('not on first preferred owner');
  await expect(fs).toContainText(`1. ${n1}`);
  await expect(fs).toContainText(`2. ${n2}`);
  await expect(fs).toContainText('Allow, 22-5 h');
  await expect(fs).toContainText('Network Name, File Server');
  const vm = roles.getByTestId('cluster-role').filter({ hasText: 'VM01' });
  await expect(vm.getByTestId('cluster-off-preferred')).toHaveCount(0);
  await expect(vm).toContainText('Prevent');
  const mark = fs.getByTestId('cluster-off-preferred');
  const color = await mark.evaluate((el) => getComputedStyle(el.firstElementChild!).color);
  expect(color).not.toBe(await page.locator('body').evaluate((el) => getComputedStyle(el).color));  // amber, not the text colour
  // Available Storage offline: Windows' normal state - muted with the reason, not amber
  await roles.getByText('Core cluster groups (2)').click();
  const quiet = roles.getByTestId('cluster-quiet-offline');
  await expect(quiet).toHaveText('Offline');
  await expect(quiet).toHaveAttribute('title', /normal state of Available Storage/);
  expect(await quiet.evaluate((el) => getComputedStyle(el).color))
    .toBe(await nodes.getByTestId('cluster-as-of').evaluate((el) => getComputedStyle(el).color));
  await roles.screenshot({ path: `screenshots/cluster-roles-${scheme}.png` });

  // a part that was not read: unknown with the reason, never healthy
  await expect(page.getByTestId('cluster-csvs').getByTestId('cluster-part-unknown')).toHaveText('Unknown - not read: timed out after 20 s');

  const storage = page.getByTestId('cluster-storage');
  await expect(storage.getByTestId('cluster-pool')).toContainText('Warning');
  await expect(storage.getByTestId('cluster-pool')).toContainText('Degraded');
  const maintenance = storage.getByTestId('cluster-disk-node').filter({ hasText: n3 });
  await expect(maintenance).toContainText('4');
  await maintenance.getByTestId('cluster-disk-toggle').click();
  await expect(storage.getByTestId('cluster-disk').first()).toContainText('Disk 20');
  await expect(storage.getByTestId('cluster-disk').first()).toContainText('In Maintenance Mode');
  await expect(page.getByTestId('cluster-readiness')).toHaveAttribute('data-ready', 'no');
  await expect(page.getByTestId('cluster-readiness')).toContainText(`node ${n3} Paused`);
  await expect(page.getByTestId('cluster-readiness')).toContainText('storage job Volume1-Repair: Running 45 %');
  await expect(storage.getByTestId('cluster-job')).toContainText('45 %');
  // Q1: the Health Service's faults, the one that holds installs first (decided by the server from the severity code,
  // whatever the agent's flag says); the readiness names it
  const faults = storage.getByTestId('cluster-health-fault');
  await expect(faults).toHaveCount(2);
  await expect(faults.first()).toContainText('Critical / Error');
  await expect(faults.first()).toContainText('holds installs');
  await expect(faults.first()).toContainText('Disk 21, Slot 1');
  await expect(faults.nth(1)).toContainText('Major / Warning');
  await expect(faults.nth(1)).not.toContainText('holds installs');
  await expect(page.getByTestId('cluster-readiness')).toContainText('Health Service fault Microsoft.Health.FaultType.PhysicalDisk.FailedMedia (Disk 21): Critical / Error');
  await storage.screenshot({ path: `screenshots/cluster-storage-${scheme}.png` });

  // the node page's cluster line links here
  await page.goto(`/nodes/${n1}`, { waitUntil: 'domcontentloaded' });
  const link = page.getByTestId('cluster-node-link');
  await expect(link).toHaveText(`Cluster node of ${name} (S2D) - Octofleet does not restart it; restart it with your cluster procedure`);
  await link.click();
  await expect(page).toHaveURL(new RegExp(`/clusters/${clusterId}$`));
});
}

// C9-1: the cluster page's tables in German show sizes in the German number format ("20,0 GB", never "20.0 GB"), as the
// run texts (C8-2). Sizes as the lab's agents read them: 20 GiB disks, a 48 TB pool with 20 TB allocated, a repair job.
test('failover clusters: the cluster page in German formats the sizes (C9-1)', async ({ page, request }) => {
  const tag = `de-${Date.now()}`;
  const name = `E2E-S2D-${tag}`;
  const clusterId = crypto.randomUUID();
  const [n1, n2] = ['a', 'b'].map((x) => `e2e-s2${x}-${tag}`);
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const disks = (node: string, maintenance: boolean) => ({
    name: node, total: 2, healthy: maintenance ? 0 : 2, warning: maintenance ? 2 : 0, unhealthy: 0, unknownHealth: 0, maintenance: maintenance ? 2 : 0,
    disks: [0, 1].map((i) => ({ name: `Disk ${i}`, serial: `SN-${node}-${i}`, health: maintenance ? 1 : 0, healthName: maintenance ? 'Warnung' : 'Fehlerfrei',
                                operationalStatus: [maintenance ? 'Im Wartungsmodus' : 'OK'], statusCodes: [maintenance ? 53270 : 2],
                                maintenance, size: 21_474_836_480 })) });
  const parts = {
    nodes: { ok: true, ms: 12, items: [{ name: n1, state: 0, stateName: 'Up' }, { name: n2, state: 2, stateName: 'Paused', drain: 2 }] },
    pools: { ok: true, ms: 400, items: [{ name: 'S2D pool', health: 0, healthName: 'Healthy', operationalStatus: ['OK'], statusCodes: [2],
                                         readOnly: false, size: 48_000_000_000_000, allocated: 20_000_000_000_000 }] },
    virtualDisks: { ok: true, ms: 300, items: [{ name: 'Volume1', health: 1, healthName: 'Warning', operationalStatus: ['Degraded'],
                                                 statusCodes: [3], resiliency: 'Mirror', size: 4_000_000_000_000 }] },
    disks: { ok: true, ms: 900, items: [disks(n1, false), disks(n2, true)] },
    jobs: { ok: true, ms: 200, items: [{ name: 'Volume1-Repair', state: 4, stateName: 'Running', running: true, percent: 45,
                                         bytesProcessed: 100_000_000_000, bytesTotal: 220_000_000_000 }] },
  };
  const cluster = { member: true, state: 'member', name, nodes: [n1, n2], s2d: true, error: null,
                    inventory: { id: clusterId, idSource: 'wmi', name, s2d: true, readAt: new Date().toISOString(), parts } };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: n1, nodeId: n1, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster } } })).ok()).toBeTruthy();

  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'de'));
  await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
  const storage = page.getByTestId('cluster-storage');
  await expect(storage.getByTestId('cluster-pool')).toContainText('43,7 TB');
  await expect(storage.getByTestId('cluster-pool')).toContainText('18,2 TB');
  await expect(storage).toContainText('3,6 TB');
  await expect(storage.getByTestId('cluster-job')).toContainText('93,1 GB / 205 GB');
  for (const toggle of await storage.getByTestId('cluster-disk-toggle').all()) await toggle.click();
  await expect(storage.getByTestId('cluster-disk')).toHaveCount(4);
  await expect(storage.getByTestId('cluster-disk').first()).toContainText('20,0 GB');
  // no size in the English format anywhere on the page
  expect((await page.locator('main').innerText()).match(/\d\.\d (?:B|KB|MB|GB|TB|PB)\b/g)).toBeNull();
  // C9-4: by the codes, not the German names - the disks with code 2 are OK, those with 53270 are in maintenance
  await expect(storage.getByTestId('cluster-disk').filter({ hasText: `SN-${n1}-0` })).toHaveAttribute('data-ok', 'yes');
  await expect(storage.getByTestId('cluster-disk').filter({ hasText: `SN-${n2}-0` })).toHaveAttribute('data-ok', 'no');
  await storage.screenshot({ path: 'screenshots/cluster-storage-german.png' });
});
