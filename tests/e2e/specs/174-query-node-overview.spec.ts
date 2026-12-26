import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Query engine, template "Node overview": one click shows one row per node with plain values in the user's language, the host
// name stays in view while the table (not the page) scrolls, and it opens the node. The CSV keeps the raw values.
test('query engine: the node overview from its template', async ({ page, request }) => {
  const name = `overview-${Date.now().toString(36)}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const push = async (path: string, data: object) => {
    const r = await request.post(`${API_URL}/api/v1/inventory/${path}`, { headers, data: { hostname: name, nodeId: name, ...data } });
    expect(r.ok(), await r.text()).toBeTruthy();
  };
  await push('system', { os: { name: 'Microsoft Windows Server 2025 Standard', version: '10.0.26100', build: '26100.1' } });
  await push('hardware', { ram: { totalGB: 15.5 }, virtualization: { isVirtual: true, hypervisor: 'Hyper-V', model: 'Virtual Machine' } });

  await page.setViewportSize({ width: 1280, height: 800 });
  await page.addInitScript(() => localStorage.setItem('locale', 'de'));
  await page.goto('/query', { waitUntil: 'domcontentloaded' });
  await page.getByRole('tab', { name: /Vorlagen/ }).click();
  await page.getByRole('button', { name: /Node overview/ }).click();
  await page.getByRole('button', { name: 'Abfrage ausführen' }).click();

  const table = page.getByTestId('query-result');
  const row = table.getByRole('row').filter({ hasText: name });
  await expect(row).toHaveCount(1);
  const columns = await table.getByRole('columnheader').allInnerTexts();
  const cell = (column: string) => row.getByRole('cell').nth(columns.indexOf(column));
  await expect(cell('is_virtual')).toHaveText('Ja');
  await expect(cell('memory_gb')).toHaveText('15,5');
  await expect(cell('last_seen')).toHaveText(/^\d{2}\.\d{2}\.\d{4}, \d{1,2}:\d{2}$/);
  await expect(cell('missing_updates')).toHaveText('-');

  const host = cell('hostname');
  await host.scrollIntoViewIfNeeded();
  await table.evaluate((el) => { el.scrollLeft = el.scrollWidth; });
  expect(await table.evaluate((el) => el.scrollLeft)).toBeGreaterThan(0);
  await expect(host).toBeInViewport({ ratio: 0.95 });   // 1 fails on a fraction of a pixel
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'CSV' }).click();
  const chunks: Buffer[] = [];
  for await (const chunk of await (await download).createReadStream()) chunks.push(chunk as Buffer);
  const line = Buffer.concat(chunks).toString().split('\n').find((l) => l.includes(name));
  expect(line).toContain('15.5');
  expect(line).toContain('true');

  await host.getByRole('link', { name }).click();
  await expect(page).toHaveURL(/\/nodes\/[0-9a-f-]{36}/);
});
