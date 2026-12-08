import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The package page's "add detection rule" dialog posted to a URL the server does not have and closed as
// if it had worked. The rule must be saved and listed under the version.
test('package page: a detection rule is saved and listed', async ({ page, request }) => {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const pkg = await (await request.post(`${API_URL}/api/v1/packages`, { headers, data: {
    name: `e2e-rules-${Date.now()}`, displayName: 'E2E detection rules',
  } })).json();
  const ver = await (await request.post(`${API_URL}/api/v1/packages/${pkg.id}/versions`, { headers, data: {
    version: '1.0', filename: 'e2e-setup.msi',
  } })).json();
  const code = '{12345678-1234-1234-1234-123456789ABC}';

  try {
    const posts: number[] = [];
    page.on('response', (r) => { if (r.url().includes('/rules') && r.request().method() === 'POST') posts.push(r.status()); });
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    await page.goto(`/packages/${pkg.id}`, { waitUntil: 'domcontentloaded' });
    await page.getByText('e2e-setup.msi').click();
    // the version's "Add rule" (the dialog is modal: its own "Add rule" is the only one then)
    await page.getByRole('button', { name: 'Add rule', exact: true }).click();
    await page.getByPlaceholder('{xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx}').fill(code);
    await page.getByRole('button', { name: 'Add rule', exact: true }).click();
    await expect(page.getByText(code)).toBeVisible();
    expect(posts).toEqual([200]);

    const saved = await (await request.get(`${API_URL}/api/v1/packages/${pkg.id}/versions/${ver.id}`, { headers })).json();
    expect(saved.detectionRules.map((r: { type: string }) => r.type)).toEqual(['msi']);
  } finally {
    await request.delete(`${API_URL}/api/v1/packages/${pkg.id}`, { headers });
  }
});
