import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Hardware -> Memory of a Linux node. Linux agents up to 0.5.6 reported a physical machine as hypervisor
// "none\nnone" (systemd-detect-virt prints "none" and exits 1; "|| echo none" added another): the page
// showed "Source: Assigned by none none", hid the memory modules and called the machine virtual. The
// server now treats such a report as a physical machine; a real virtual machine keeps its hypervisor.
const ram = {
  totalGB: 16, usableGB: 15.4, moduleCount: 2,
  modules: [
    { capacityGB: 8, deviceLocator: 'Controller0-ChannelA', bankLabel: 'BANK 0', memoryType: 'LPDDR5', speedMHz: 6400 },
    // dmidecode's placeholder locator: the bank names the slot
    { capacityGB: 8, deviceLocator: 'Not Specified', bankLabel: 'BANK 1', memoryType: 'LPDDR5', speedMHz: 6400 },
  ],
};

for (const scheme of ['light', 'dark'] as const) {
test(`Linux node: memory source without "none none" (${scheme})`, async ({ page, request }) => {
  const stamp = `${scheme}-${Date.now()}`;
  const laptop = `e2e-linux-mem-${stamp}`;
  const vm = `e2e-linux-mem-vm-${stamp}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  for (const [hostname, virtualization] of [
    [laptop, { isVirtual: true, hypervisor: 'none\nnone', manufacturer: 'Example Computers', model: 'Notebook 14' }],
    [vm, { isVirtual: true, hypervisor: 'KVM', manufacturer: 'QEMU', model: 'Standard PC (Q35 + ICH9, 2009)' }],
  ] as const) {
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Ubuntu 26.04 LTS' } },
      hardware: { cpu: { name: 'Example CPU', cores: 8 }, ram, virtualization },
    } })).ok()).toBeTruthy();
  }

  await page.emulateMedia({ colorScheme: scheme });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${laptop}`, { waitUntil: 'domcontentloaded' });
  const memory = page.getByTestId('node-memory');
  await expect(memory).toContainText('16.0 GB');
  await expect(memory).toContainText('15.4 GB usable by the operating system');
  await expect(memory).not.toContainText(/none/i);
  await expect(memory).not.toContainText('Assigned by');
  // the modules of a physical machine are listed; a placeholder locator is not a slot name. A locator too
  // long for the label column: the slots are numbered, the locator and bank are the hover text
  await expect(memory.locator('dt', { hasText: /^Slot 1$/ })).toHaveAttribute('title', 'Controller0-ChannelA · BANK 0');
  await expect(memory.locator('dt', { hasText: /^Slot 2$/ })).toHaveAttribute('title', 'BANK 1');
  await expect(memory).toContainText('8 GB · LPDDR5 · 6400 MHz');
  await expect(memory).not.toContainText('Not Specified');
  // Virtualization: a physical machine, no "none"
  const virt = page.locator('section').filter({ has: page.getByRole('heading', { level: 2, name: /Virtualization/ }) });
  await expect(virt).toContainText('Physical');
  await expect(virt).not.toContainText(/none/i);
  await memory.scrollIntoViewIfNeeded();
  await page.screenshot({ path: `screenshots/linux-memory-source-${scheme}.png` });

  // a real virtual machine: the hypervisor assigns the memory, no slots
  await page.goto(`/nodes/${vm}`, { waitUntil: 'domcontentloaded' });
  const vmMemory = page.getByTestId('node-memory');
  await expect(vmMemory).toContainText('Assigned by KVM');
  await expect(vmMemory).not.toContainText('Slot');
});
}
