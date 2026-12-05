import { test, expect, Page, Request } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The repository and the provisioning admin page used to send a hard-coded X-API-Key (and the
// provisioning page compiled NEXT_PUBLIC_API_KEY into the bundle). Both now work with the signed-in
// user's session only, and the built JavaScript carries no API key.

function recordApiRequests(page: Page): Request[] {
  const seen: Request[] = [];
  page.on('request', (r) => { if (r.url().includes('/api/v1/')) seen.push(r); });
  return seen;
}

// No request of the page sends an API key; the page's own routes (`path`) carry the session token
function expectSessionOnly(requests: Request[], path: string) {
  const own = requests.filter((r) => r.url().includes(`/api/v1/${path}`));
  expect(own.length).toBeGreaterThan(0);
  for (const r of requests) expect(r.headers()['x-api-key'], `${r.method()} ${r.url()}`).toBeUndefined();
  for (const r of own) expect(r.headers()['authorization'], `${r.method()} ${r.url()}`).toMatch(/^Bearer /);
}

test('repository: upload and delete a file with the session only', async ({ page, request }) => {
  const requests = recordApiRequests(page);
  const name = `e2e-repo-${Date.now()}.ps1`;
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/repo', { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: /Upload/ }).click();
  await page.locator('input[name="file"]').setInputFiles({ name, mimeType: 'text/plain', buffer: Buffer.from('Write-Output "hi"\n') });
  const uploaded = page.waitForResponse((r) => r.url().endsWith('/api/v1/repo/upload') && r.request().method() === 'POST');
  const form = page.locator('form').filter({ has: page.locator('input[name="file"]') });
  await form.getByRole('button', { name: 'Upload', exact: true }).click();
  const res = await uploaded;
  // multipart, not a JSON-encoded FormData ("{}", which the backend refused)
  expect(res.request().headers()['content-type']).toMatch(/^multipart\/form-data; boundary=/);
  expect(res.status()).toBe(200);
  const { id } = await res.json();
  await expect(page.getByText(name).first()).toBeVisible();
  expectSessionOnly(requests, 'repo/');

  const headers = await getAuthHeaders();
  expect((await request.delete(`${API_URL}/api/v1/repo/files/${id}`, { headers: { Authorization: headers.Authorization } })).ok()).toBeTruthy();
});

test('provisioning admin: loads images and templates with the session only', async ({ page }) => {
  const requests = recordApiRequests(page);
  const images = page.waitForResponse((r) => r.url().includes('/api/v1/provisioning/images'));
  await page.goto('/provisioning/admin', { waitUntil: 'domcontentloaded' });
  expect((await images).status()).toBe(200);
  expectSessionOnly(requests, 'provisioning/');
});

test('the agent key alone cannot use the repository routes', async ({ request }) => {
  const key = (await getAuthHeaders())['X-API-Key'];
  expect((await request.get(`${API_URL}/api/v1/repo/files`, { headers: { 'X-API-Key': key } })).status()).toBe(403);
  expect((await request.get(`${API_URL}/api/v1/provisioning/images`, { headers: { 'X-API-Key': key } })).status()).toBe(403);
});

test('the built JavaScript contains no API key', async ({ request }) => {
  const scripts = new Set<string>();
  for (const path of ['/', '/repo', '/provisioning/admin', '/reports', '/login']) {
    const html = await (await request.get(path)).text();
    for (const m of html.matchAll(/["'](\/_next\/static\/[^"']+\.js)["']/g)) scripts.add(m[1]);
  }
  expect(scripts.size).toBeGreaterThan(0);
  for (const src of scripts) {
    const js = await (await request.get(src)).text();
    expect(js, src).not.toContain('octofleet-inventory-dev-key');
    expect(js, src).not.toMatch(/X-API-Key/i);
    expect(js, src).not.toContain('NEXT_PUBLIC_API_KEY');
  }
});
