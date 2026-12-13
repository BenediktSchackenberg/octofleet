import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Hardware on the node page:
// - memory slots get short, distinct labels: a laptop's soldered memory ("Bottom-OnBoard 1" ... "8") showed
//   eight identical "Slot Bottom-OnBoar..." labels; now "Slot 1" ... "Slot 8", the locator as hover text
// - a 2-socket Windows server reports its processors as a list (one Win32_Processor row per socket): the
//   Processor section was missing; the server joins them into one processor with the machine's totals
const laptopRam = {
  totalGB: 64, moduleCount: 8,
  modules: Array.from({ length: 8 }, (_, i) => ({
    capacityGB: 8, deviceLocator: `Bottom-OnBoard ${i + 1}`, bankLabel: `Channel${'ABCD'[i >> 1]}${i % 2}`,
    memoryType: 'LPDDR5', speedMHz: 7500,
  })),
};
const socket = (designation: string) => ({
  name: 'Example Xeon 6000 @ 2.10GHz', manufacturer: 'GenuineIntel', cores: 16, logicalProcessors: 32,
  maxClockSpeedMHz: 2100, architecture: 'x64', socketDesignation: designation, l2CacheKB: 32768, l3CacheKB: 38400,
});

for (const scheme of ['light', 'dark'] as const) {
test(`node page: distinct memory slots, 2-socket processor (${scheme})`, async ({ page, request }) => {
  const stamp = `${scheme}-${Date.now()}`;
  const laptop = `e2e-hw-laptop-${stamp}`;
  const server = `e2e-hw-2socket-${stamp}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const physical = { isVirtual: false, hypervisor: '', manufacturer: 'Example Computers', model: 'Example Server' };
  for (const [hostname, os, hardware] of [
    [laptop, 'Microsoft Windows 11 Pro', { cpu: { name: 'Example Mobile CPU', cores: 12 }, ram: laptopRam, virtualization: physical }],
    [server, 'Microsoft Windows Server 2025 Datacenter', {
      cpu: [socket('P0'), socket('P1')], ram: { totalGB: 512 }, virtualization: physical,
      disks: { physical: [{ deviceId: '\\\\.\\PHYSICALDRIVE0', model: 'Example NVMe SSD', sizeGB: 447.13, interfaceType: 'SCSI' }] },
    }],
  ] as const) {
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: os } }, hardware,
    } })).ok()).toBeTruthy();
  }

  await page.emulateMedia({ colorScheme: scheme });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${laptop}`, { waitUntil: 'domcontentloaded' });
  const memory = page.getByTestId('node-memory');
  await expect(memory).toContainText('64.0 GB');
  const labels = memory.locator('dt', { hasText: /^Slot/ });
  await expect(labels).toHaveCount(8);
  expect(await labels.allTextContents()).toEqual(Array.from({ length: 8 }, (_, i) => `Slot ${i + 1}`));
  await expect(labels.first()).toHaveAttribute('title', 'Bottom-OnBoard 1 · ChannelA0');
  await expect(labels.last()).toHaveAttribute('title', 'Bottom-OnBoard 8 · ChannelD1');
  // not cut off: each label fits its column
  for (const label of await labels.all()) {
    expect(await label.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBeTruthy();
  }
  await memory.scrollIntoViewIfNeeded();
  await page.screenshot({ path: `screenshots/node-memory-slots-${scheme}.png` });

  await page.goto(`/nodes/${server}`, { waitUntil: 'domcontentloaded' });
  const hardware = page.locator('#hardware');
  const processor = hardware.locator('div').filter({ has: page.getByRole('heading', { level: 3, name: 'Processor' }) }).last();
  await expect(processor).toContainText('Example Xeon 6000 @ 2.10GHz');
  const row = (label: string) => processor.locator('dt', { hasText: new RegExp(`^${label}$`) }).locator('xpath=following-sibling::dd');
  await expect(row('Sockets')).toHaveText('2');
  await expect(row('Cores')).toHaveText('32');
  await expect(row('Threads')).toHaveText('64');
  await expect(row('Socket')).toHaveText('P0, P1');
  await expect(hardware).toContainText('Example NVMe SSD');
  await processor.scrollIntoViewIfNeeded();
  await page.screenshot({ path: `screenshots/node-2-socket-processor-${scheme}.png` });
});
}
