import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders, runAlone } from './helpers';

// not while spec 146 has Settings -> Failover clusters Off (the cluster pages say "turned off" then)
runAlone('failover-clusters');

// Failover clusters after the first real test: a 2-node guest cluster whose nodes are VMs on a 3-node S2D cluster is
// linked both ways (by UUID); the S2D cluster is ready for the next node; a node's disks open with problems first and
// every column; a role shows its disk resource with size. Light and dark. Invented names (cluster-1, node-a).
for (const scheme of ['light', 'dark'] as const) {
test(`failover clusters: guest clusters, readiness, disks (${scheme})`, async ({ page, request }) => {
  const tag = `${scheme}-${Date.now()}`;
  const hostName = `cluster-1-${tag}`, guestName = `cluster-2-${tag}`;
  const hostId = crypto.randomUUID(), guestId = crypto.randomUUID();
  const [ha, hb, hc] = ['a', 'b', 'c'].map((x) => `node-${x}-${tag}`);
  const [ga, gb] = ['a', 'b'].map((x) => `guest-${x}-${tag}`);
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const up = (names: string[]) => ({ ok: true, items: names.map((n) => ({ name: n, state: 0, stateName: 'Up' })) });
  const vm = (name: string, owner: string) => ({ name, type: 111, typeName: 'Virtual machine', isCore: false, state: 0,
    stateName: 'Online', ownerNode: owner, preferredOwners: [], resources: [] });
  const disk = (name: string, extra: object = {}) => ({ name, serial: `SER-${name.slice(-2)}`, health: 0, healthName: 'Healthy',
    operationalStatus: ['OK'], statusCodes: [2], maintenance: false, usage: 'Auto-Select', mediaType: 'HDD', bus: 'SAS', size: 4_000_000_000_000,
    enclosure: 1, slot: Number(name.slice(-1)), ...extra });
  const hostParts = {
    nodes: up([ha, hb, hc]),
    roles: { ok: true, items: [vm(ga.toUpperCase(), ha), vm(gb, hb)] },
    virtualDisks: { ok: true, items: [{ name: 'Volume1', health: 0, healthName: 'Healthy', operationalStatus: ['OK'], statusCodes: [2] }] },
    jobs: { ok: true, items: [] },
    disks: { ok: true, items: [
      { name: ha, total: 3, healthy: 3, warning: 0, unhealthy: 0, unknownHealth: 0, maintenance: 0,
        disks: [disk('Disk 11'), disk('Disk 12'), disk('Disk 10', { usage: 'Journal', mediaType: 'SSD', bus: 'NVMe' })] }] },
  };
  const push = async (hostname: string, cid: string, name: string, s2d: boolean, parts: object) => {
    const cluster = { member: true, state: 'member', name, nodes: [], s2d, error: null,
                      inventory: { id: cid, idSource: 'wmi', name, s2d, readAt: new Date().toISOString(), parts } };
    const r = await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster } } });
    expect(r.ok()).toBeTruthy();
  };
  await push(ha, hostId, hostName, true, hostParts);
  await push(hb, hostId, hostName, true, {});
  await push(ga, guestId, guestName, false, {
    nodes: up([ga, gb]),
    roles: { ok: true, items: [{ name: 'fs-1', type: 100, typeName: 'File server', isCore: false, state: 0, stateName: 'Online',
      ownerNode: ga, preferredOwners: [ga], resources: [
        { name: 'Cluster Disk 2', type: 'Physical Disk', state: 2, stateName: 'Online', size: 107_374_182_400 },
        { name: 'fs-1', type: 'Network Name', state: 2, stateName: 'Online' }] }] },
  });
  await push(gb, guestId, guestName, false, {});
  const id = async (host: string) => (await (await request.get(`${API_URL}/api/v1/nodes/${host}`, { headers })).json()).id as string;

  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));

  // the guest cluster's page: its nodes run as VMs on cluster-1, per node its host
  await page.goto(`/clusters/${guestId}`, { waitUntil: 'domcontentloaded' });
  const guestOf = page.getByTestId('cluster-guest-of');
  await expect(guestOf).toContainText(`Guest cluster: its nodes run as VMs on ${hostName} (${ga} on ${ha}, ${gb} on ${hb})`);
  await expect(guestOf.getByTestId('cluster-guest-link')).toHaveAttribute('href', `/clusters/${hostId}`);
  await expect(guestOf.getByRole('link', { name: ha })).toHaveAttribute('href', `/nodes/${await id(ha)}`);
  await expect(guestOf.getByRole('link', { name: ga })).toHaveAttribute('href', `/nodes/${await id(ga)}`);
  await expect(page.getByTestId('cluster-readiness')).toHaveCount(0);  // no S2D: no readiness line
  // the file server role with its disk resource and size
  const disks = page.getByTestId('cluster-role').filter({ hasText: 'fs-1' }).getByTestId('cluster-role-disks');
  await expect(disks).toContainText('Cluster Disk 2');
  await expect(disks).toContainText('100 GB');
  await expect(disks).toContainText('Online');
  await page.locator('div.space-y-1').first().screenshot({ path: `screenshots/cluster-guest-of-${scheme}.png` });

  // the host cluster's page: the guest cluster the other way round, ready for the next node
  await page.goto(`/clusters/${hostId}`, { waitUntil: 'domcontentloaded' });
  const guests = page.getByTestId('cluster-guests');
  await expect(guests).toContainText(`Guest clusters on this cluster: ${guestName} (${ga} on ${ha}, ${gb} on ${hb})`);
  await expect(guests.getByTestId('cluster-guest-link')).toHaveAttribute('href', `/clusters/${guestId}`);
  const ready = page.getByTestId('cluster-readiness');
  await expect(ready).toHaveAttribute('data-ready', 'yes');
  await expect(ready).toHaveText('Ready for the next node: yes');
  await expect(ready.locator('[title]')).toHaveAttribute('title', /Cluster-Aware Updating/);

  // a node's disks: the summary row, opened every disk with all columns
  const storage = page.getByTestId('cluster-storage');
  const row = storage.getByTestId('cluster-disk-node').filter({ hasText: ha });
  await expect(storage.getByTestId('cluster-disk')).toHaveCount(0);
  await row.getByTestId('cluster-disk-toggle').click();
  const list = storage.getByTestId('cluster-disk');
  await expect(list).toHaveCount(3);
  await expect(list.nth(0)).toContainText('Disk 10');
  await expect(list.nth(0)).toContainText('Journal');
  await expect(list.nth(0)).toContainText('NVMe');
  await expect(list.nth(0)).toContainText('SER-10');
  await expect(list.nth(0)).toContainText('1 / 0');
  await expect(list.nth(0)).toContainText('3.6 TB');
  await storage.screenshot({ path: `screenshots/cluster-disks-ready-${scheme}.png` });

  // a disk in maintenance and one lost: listed first, the line says not ready
  await push(ha, hostId, hostName, true, { ...hostParts, disks: { ok: true, items: [
    { name: ha, total: 3, healthy: 1, warning: 1, unhealthy: 1, unknownHealth: 0, maintenance: 1,
      disks: [disk('Disk 10'), disk('Disk 11', { health: 2, healthName: 'Unhealthy', operationalStatus: ['Lost Communication'], statusCodes: [13] }),
              disk('Disk 12', { health: 1, healthName: 'Warning', operationalStatus: ['In Maintenance Mode'], statusCodes: [53270], maintenance: true })] }] } });
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(ready).toHaveAttribute('data-ready', 'no');
  await expect(ready).toContainText('Ready for the next node: no - 1 disks in maintenance; 2 disks not healthy');
  await storage.getByTestId('cluster-disk-node').filter({ hasText: ha }).getByTestId('cluster-disk-toggle').click();
  await expect(list.nth(0)).toContainText('Lost Communication');
  await expect(list.nth(1)).toContainText('In Maintenance Mode');
  await expect(list.nth(2)).toContainText('Disk 10');
  await expect(list.nth(0)).toHaveAttribute('data-ok', 'no');
  await storage.screenshot({ path: `screenshots/cluster-disks-problems-${scheme}.png` });
});
}
