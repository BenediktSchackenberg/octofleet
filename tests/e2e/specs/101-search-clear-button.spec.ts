import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Search fields have an x that empties them (the shared SearchInput): the list is whole again and a query the
// page keeps in the URL is removed from it. Before, the Jobs search had only the browser's own x (barely visible
// in dark mode, none in Firefox) and the node's Software search had none.
test('Search fields: the x empties the search, the list is whole again, the URL query is gone', async ({ page, request }) => {
  const stamp = Date.now();
  const hostname = `e2e-search-x-${stamp}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Standard' } },
      software: { software: [{ name: `Alpha Tool ${stamp}`, version: '1.0' }, { name: `Beta Suite ${stamp}`, version: '2.0' }] },
    },
  })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();
  for (const name of [`e2e search apple ${stamp}`, `e2e search pear ${stamp}`]) {
    expect((await request.post(`${API_URL}/api/v1/jobs`, {
      headers, data: { name, targetType: 'device', targetId: node.id, commandType: 'script', commandData: { script: 'true' } },
    })).ok()).toBeTruthy();
  }

  // Jobs: the search is kept in the URL (?q=)
  await page.goto(`/jobs?node=${node.id}&range=all`, { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  const rows = page.locator('tbody tr');
  await expect(rows).toHaveCount(2);
  const search = page.getByTestId('jobs-search');
  await expect(page.getByTestId('jobs-search-clear')).toHaveCount(0);   // nothing typed, no x
  await search.fill('apple');
  await expect(page).toHaveURL(/[?&]q=apple/);
  await expect(rows).toHaveCount(1);
  await page.getByRole('button', { name: 'Clear the search' }).click();
  await expect(search).toHaveValue('');
  await expect(search).toBeFocused();
  await expect(rows).toHaveCount(2);
  await expect(page).not.toHaveURL(/[?&]q=/);
  await expect(page).toHaveURL(new RegExp(`node=${node.id}`));          // the other filters stay
  // Escape does the same
  await search.fill('pear');
  await expect(rows).toHaveCount(1);
  await search.press('Escape');
  await expect(search).toHaveValue('');
  await expect(rows).toHaveCount(2);
  await expect(page).not.toHaveURL(/[?&]q=/);

  // The node's Software tab
  await page.goto(`/nodes/${node.id}?tab=software`, { waitUntil: 'domcontentloaded' });
  const software = page.getByTestId('software-search');
  await expect(page.getByText(`Beta Suite ${stamp}`)).toBeVisible();
  await software.fill('alpha');
  await expect(page.getByText(`Beta Suite ${stamp}`)).toHaveCount(0);
  await expect(page.getByText(`Alpha Tool ${stamp}`)).toBeVisible();
  await page.getByTestId('software-search-clear').click();
  await expect(software).toHaveValue('');
  await expect(page.getByText(`Beta Suite ${stamp}`)).toBeVisible();
  await expect(page.getByText(`Alpha Tool ${stamp}`)).toBeVisible();
});
