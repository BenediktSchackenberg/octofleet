import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders, runAlone } from './helpers';

// not while spec 146 has Settings -> Failover clusters Off (the cluster pages say "turned off" then)
runAlone('failover-clusters');

// Failover clusters: the cluster's own name and addresses in the header (core cluster group; IPv6 and DHCP marked), a
// role's client access point (empty for VM roles), a role disk backed by a shared VHDX, and the Enclosure / slot column
// only when a disk has one. Light and dark. Invented names (cluster-3, node-a).
for (const scheme of ['light', 'dark'] as const) {
test(`failover clusters: access points, shared VHDX, enclosure column (${scheme})`, async ({ page, request }) => {
  const tag = `${scheme}-${Date.now()}`;
  const guestName = `cluster-3-${tag}`, s2dName = `cluster-4-${tag}`;
  const guestId = crypto.randomUUID(), s2dId = crypto.randomUUID();
  const [ga, gb] = ['a', 'b'].map((x) => `node-${x}-${tag}`);
  const sa = `s2d-a-${tag}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const up = (names: string[]) => ({ ok: true, items: names.map((n) => ({ name: n, state: 0, stateName: 'Up' })) });
  const res = (name: string, type: string, extra: object = {}) => ({ name, type, state: 2, stateName: 'Online', ...extra });
  const push = async (hostname: string, cid: string, name: string, s2d: boolean, parts: object) => {
    const cluster = { member: true, state: 'member', name, nodes: [], s2d, error: null,
                      inventory: { id: cid, idSource: 'wmi', name, s2d, readAt: new Date().toISOString(), parts } };
    const r = await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster } } });
    expect(r.ok()).toBeTruthy();
  };
  await push(ga, guestId, guestName, false, {
    nodes: up([ga, gb]),
    roles: { ok: true, items: [
      { name: 'Cluster Group', type: 1, typeName: 'Core cluster', isCore: true, state: 0, stateName: 'Online', ownerNode: ga,
        preferredOwners: [], resources: [
          res('Cluster Name', 'Network Name', { dnsName: guestName }),
          res('Cluster IP Address', 'IP Address', { address: '10.20.0.10', prefixLength: 24, subnetMask: '255.255.255.0', dhcp: false, ipv6: false }),
          res('Cluster IP Address 2', 'IP Address', { address: '10.21.0.77', prefixLength: 16, subnetMask: '255.255.0.0', dhcp: true, ipv6: false }),
          res('Cluster IPv6 Address', 'IPv6 Address', { address: 'fd00::10', prefixLength: 64, ipv6: true })] },
      { name: 'fs-1', type: 100, typeName: 'File server', isCore: false, state: 0, stateName: 'Online', ownerNode: ga,
        preferredOwners: [ga], resources: [
          res('fs-1', 'Network Name', { dnsName: 'fs-1' }),
          res('IP Address 10.20.0.31', 'IP Address', { address: '10.20.0.31', prefixLength: 24, subnetMask: '255.255.255.0', dhcp: false, ipv6: false }),
          res('Cluster Disk 1', 'Physical Disk', { size: 25_178_514_669_568, model: 'Msft Virtual Disk', virtualDisk: true }),
          res('Cluster Disk 2', 'Physical Disk', { size: 107_374_182_400, model: 'ACME SAN LUN', virtualDisk: false })] },
      { name: 'vm-1', type: 111, typeName: 'Virtual machine', isCore: false, state: 0, stateName: 'Online', ownerNode: gb,
        preferredOwners: [], resources: [res('Virtual Machine vm-1', 'Virtual Machine')] }] },
  });

  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/clusters/${guestId}`, { waitUntil: 'domcontentloaded' });

  // header: the cluster's name, then its addresses IPv4 first; IPv6 and DHCP marked
  const access = page.getByTestId('cluster-access');
  await expect(access).toContainText('Cluster name and addresses:');
  await expect(access.getByTestId('access-name')).toHaveText(guestName);
  const addresses = access.getByTestId('access-address');
  await expect(addresses).toHaveText(['10.20.0.10/24', '10.21.0.77/16DHCP', 'fd00::10/64IPv6']);
  await expect(addresses.nth(0)).toHaveAttribute('title', /Subnet mask 255\.255\.255\.0/);
  await expect(access.getByTestId('access-dhcp')).toHaveCount(1);
  await expect(access.getByTestId('access-ipv6')).toHaveCount(1);

  // roles: the file server's client access point; the VM role's cell empty
  const fs = page.getByTestId('cluster-role').filter({ hasText: 'fs-1' });
  await expect(fs.getByTestId('cluster-role-access')).toContainText('fs-1');
  await expect(fs.getByTestId('cluster-role-access')).toContainText('10.20.0.31/24');
  const vm = page.getByTestId('cluster-role').filter({ hasText: 'vm-1' });
  await expect(vm.getByTestId('cluster-role-access')).toHaveText('');
  // the shared VHDX disk, the SAN disk as before
  const disks = fs.getByTestId('cluster-role-disk');
  await expect(disks.nth(0)).toContainText('Cluster Disk 1 - 22.9 TB - virtual disk (shared VHDX)');
  await expect(disks.nth(0)).toHaveAttribute('title', 'Msft Virtual Disk');
  await expect(disks.nth(1)).toContainText('Cluster Disk 2 - 100 GB');
  await expect(disks.nth(1)).not.toContainText('VHDX');
  await page.getByTestId('cluster-page').locator('div.space-y-1').first().screenshot({ path: `screenshots/cluster-access-${scheme}.png` });
  await page.getByTestId('cluster-role').first().locator('xpath=ancestor::table').screenshot({ path: `screenshots/cluster-roles-access-${scheme}.png` });

  // German and Spanish texts
  for (const [locale, text] of [['de', 'virtueller Datenträger (freigegebene VHDX)'], ['es', 'disco virtual (VHDX compartido)']]) {
    await page.evaluate((l) => localStorage.setItem('locale', l), locale);
    await page.addInitScript((l) => localStorage.setItem('locale', l), locale);
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('cluster-role-disk').first()).toContainText(text);
  }
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));

  // S2D disks without enclosure / slot (direct NVMe): no such column; one disk with a slot: the column is back
  const nvme = (name: string, extra: object = {}) => ({ name, serial: `SER-${name.slice(-2)}`, health: 0, healthName: 'Healthy',
    operationalStatus: ['OK'], statusCodes: [2], maintenance: false, usage: 'Auto-Select', mediaType: 'SSD', bus: 'NVMe', size: 3_840_000_000_000, ...extra });
  const s2dParts = (disks: object[]) => ({ nodes: up([sa]), roles: { ok: true, items: [] },
    virtualDisks: { ok: true, items: [] }, jobs: { ok: true, items: [] },
    disks: { ok: true, items: [{ name: sa, total: disks.length, healthy: disks.length, warning: 0, unhealthy: 0, unknownHealth: 0,
      maintenance: 0, disks }] } });
  await push(sa, s2dId, s2dName, true, s2dParts([nvme('Disk 01'), nvme('Disk 02')]));
  await page.goto(`/clusters/${s2dId}`, { waitUntil: 'domcontentloaded' });
  const storage = page.getByTestId('cluster-storage');
  await storage.getByTestId('cluster-disk-node').filter({ hasText: sa }).getByTestId('cluster-disk-toggle').click();
  const list = storage.getByTestId('cluster-disk-list');
  await expect(storage.getByTestId('cluster-disk')).toHaveCount(2);
  await expect(list.getByRole('columnheader', { name: 'Enclosure / slot' })).toHaveCount(0);
  await expect(list.getByTestId('cluster-disk-location')).toHaveCount(0);
  await storage.screenshot({ path: `screenshots/cluster-disks-no-enclosure-${scheme}.png` });

  await push(sa, s2dId, s2dName, true, s2dParts([nvme('Disk 01'), nvme('Disk 02', { slot: 4 })]));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await storage.getByTestId('cluster-disk-node').filter({ hasText: sa }).getByTestId('cluster-disk-toggle').click();
  await expect(list.getByRole('columnheader', { name: 'Enclosure / slot' })).toHaveCount(1);
  await expect(list.getByTestId('cluster-disk-location')).toHaveText(['-', '- / 4']);
});
}
