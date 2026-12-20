import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders, runAlone } from './helpers';

// not while spec 146 has Settings -> Failover clusters Off (the cluster pages say "turned off" then)
runAlone('failover-clusters');

// Hardware -> Disks of an S2D cluster node: Windows' disk list (Win32_DiskDrive) shows only the boot disk, as a storage
// pool claims the others. The node page lists the node's own pool disks from the cluster inventory, marked "in storage
// pool (<cluster>)" with media type, size, bus and health, linked to the cluster's page by its UUID; the other node's
// disks are not listed. Light and dark. Invented names (s2d-1, node-a).
for (const scheme of ['light', 'dark'] as const) {
test(`node page: an S2D node's pool disks under Hardware -> Disks (${scheme})`, async ({ page, request }) => {
  const tag = `${scheme}-${Date.now()}`;
  const clusterName = `s2d-1-${tag}`, cid = crypto.randomUUID();
  const [na, nb] = ['a', 'b'].map((x) => `node-${x}-${tag}`);
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const disk = (name: string, extra: object = {}) => ({ name, serial: `SER-${name.slice(-2)}`, health: 0, healthName: 'Healthy',
    operationalStatus: ['OK'], statusCodes: [2], maintenance: false, usage: 'Auto-Select', mediaType: 'SSD', bus: 'NVMe', size: 3_840_755_982_336,
    enclosure: null, slot: null, ...extra });
  const group = (name: string, disks: object[]) => ({ name, total: disks.length, healthy: disks.length, warning: 0, unhealthy: 0,
    unknownHealth: 0, maintenance: 0, disks });
  const parts = {
    nodes: { ok: true, items: [na, nb].map((n) => ({ name: n, state: 0, stateName: 'Up' })) },
    disks: { ok: true, items: [
      group(na.toUpperCase(), [disk('Disk 2', { health: 1, healthName: 'Warning', operationalStatus: ['In Maintenance Mode'], statusCodes: [53270], maintenance: true }),
                               disk('Disk 1'), disk('Disk 3', { mediaType: 'HDD', bus: 'SAS', size: 4_000_787_030_016 })]),
      group(`${nb}.example.test`, [disk('Disk 7')])] },
  };
  for (const hostname of [na, nb]) {
    const r = await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname,
      hardware: { cpu: { name: 'Example Xeon', cores: 16 },
                  disks: { physical: [{ deviceId: '\\\\.\\PHYSICALDRIVE0', model: 'Example Boot SSD', sizeGB: 480, interfaceType: 'SCSI' }] } },
      system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' },
                cluster: { member: true, state: 'member', name: clusterName, nodes: [na, nb], s2d: true, error: null,
                           inventory: { id: cid, idSource: 'wmi', name: clusterName, s2d: true, readAt: new Date().toISOString(), parts } } } } });
    expect(r.ok()).toBeTruthy();
  }
  const nodeId = (await (await request.get(`${API_URL}/api/v1/nodes/${na}`, { headers })).json()).id as string;

  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${nodeId}`, { waitUntil: 'domcontentloaded' });

  const disks = page.locator('#hardware').locator('div').filter({ has: page.getByRole('heading', { level: 3, name: 'Disks' }) }).last();
  // the boot disk from Windows' list first, then the node's three pool disks (problems first), not node-b's
  await expect(disks).toContainText('Example Boot SSD');
  const pool = disks.getByTestId('pool-disk');
  await expect(pool).toHaveCount(3);
  await expect(pool.nth(0)).toContainText('SSD · 3.5 TB · NVMe · Warning');
  await expect(pool.nth(0)).toContainText(`In Maintenance Mode · in storage pool (${clusterName})`);
  await expect(pool.nth(1)).toContainText('SSD · 3.5 TB · NVMe · Healthy');
  await expect(pool.nth(2)).toContainText('HDD · 3.6 TB · SAS · Healthy');
  await expect(disks).not.toContainText('Disk 7');
  const link = pool.nth(0).getByTestId('pool-disk-cluster');
  await expect(link).toHaveText(`in storage pool (${clusterName})`);
  await expect(link).toHaveAttribute('href', `/clusters/${cid}`);
  await disks.scrollIntoViewIfNeeded();
  await page.screenshot({ path: `screenshots/node-pool-disks-${scheme}.png` });

  await link.click();
  await expect(page).toHaveURL(new RegExp(`/clusters/${cid}$`));
});
}
