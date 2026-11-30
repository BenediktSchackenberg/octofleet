import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Windows node page, Hardware: the EFI and recovery partitions (no drive letter) in MB with their
// warnings, the volume's file system, and where WinRE is. The MSR has no file system: its size only.
test('node page: system partitions and WinRE', async ({ page, request }) => {
  const name = `e2e-syspart-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const disks = {
    physical: [{ model: 'Virtual Disk', deviceId: '0', sizeGB: 127 }],
    volumes: [{ driveLetter: 'C:', volumeName: 'Windows', fileSystem: 'NTFS', sizeGB: 126, freeGB: 60, usedPercent: 52 }],
    systemPartitions: [
      { role: 'efi', fileSystem: 'FAT32', sizeMB: 100, freeMB: 68, usedPercent: 32, holdsWinre: false },
      { role: 'msr', fileSystem: null, sizeMB: 16, freeMB: null, usedPercent: null, holdsWinre: false },
      { role: 'recovery', fileSystem: 'NTFS', sizeMB: 750, freeMB: 120, usedPercent: 84, holdsWinre: true },
    ],
    winre: { enabled: true, location: 'recovery', diskNumber: 0, partitionNumber: 4 },
  };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: name, nodeId: name, hardware: { cpu: { name: 'Test CPU', cores: 2 }, disks },
    system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' } },
  } })).ok()).toBeTruthy();

  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${name}?tab=hardware`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByText('EFI system partition', { exact: true })).toBeVisible();
  await expect(page.getByText('Recovery partition', { exact: true })).toBeVisible();
  await expect(page.getByText('Less than 250 MB free - WinRE updates can fail')).toBeVisible();
  await expect(page.getByText('120 MB', { exact: true })).toBeVisible();
  await expect(page.getByText('NTFS · WinRE')).toBeVisible();
  await expect(page.getByText('on the recovery partition')).toBeVisible();
  // the MSR: its size and "no file system", no usage bar and no "free of"
  await expect(page.getByText('16 MB', { exact: true })).toBeVisible();
  await expect(page.getByText('no file system', { exact: true })).toBeVisible();
  await expect(page.getByText('free of 16 MB')).toHaveCount(0);
  await page.evaluate(() => localStorage.removeItem('locale'));
});
