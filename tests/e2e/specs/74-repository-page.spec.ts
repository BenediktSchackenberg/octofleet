import { test, expect } from '@playwright/test';

// The repository page: typing in the search sends one request for the list (it sent one at once and one
// 300 ms later for every keystroke), and the download link and "Copy URL" point at the file - the server
// sends downloadUrl with /api/v1, the page put /api/v1 in front again (404).
test('repository: one list request per search, download links without a doubled /api/v1', async ({ page }) => {
  const fileId = '11111111-2222-3333-4444-555555555555';
  const listRequests: string[] = [];
  await page.route('**/api/v1/repo/files**', async (route) => {
    listRequests.push(new URL(route.request().url()).search);
    await route.fulfill({ json: { files: [{
      id: fileId, filename: 'tool.msi', displayName: 'Tool', version: '1.0', type: 'msi', category: 'tools',
      size: 1024, sha256: 'a'.repeat(64), downloads: 0, uploadedBy: 'admin', createdAt: '2026-12-01T10:00:00Z',
      downloadUrl: `/api/v1/repo/download/${fileId}`,
    }] } });
  });
  await page.addInitScript(() => {
    localStorage.setItem('locale', 'en');
    const w = window as unknown as { __copied?: string };
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async (text: string) => { w.__copied = text; } } });
    document.execCommand = ((cmd: string) => {
      if (cmd === 'copy') w.__copied = (document.querySelector('textarea[readonly]') as HTMLTextAreaElement | null)?.value;
      return true;
    }) as typeof document.execCommand;
  });
  await page.goto('/repo', { waitUntil: 'domcontentloaded' });
  await expect(page.getByText('Tool', { exact: true })).toBeVisible();
  expect(listRequests).toHaveLength(1);  // the first load: one request, not two

  // typing a word: one request after the last keystroke
  await page.getByPlaceholder(/Search files/).pressSequentially('tool', { delay: 60 });
  await page.waitForTimeout(800);
  expect(listRequests.filter((q) => q.includes('search='))).toEqual(['?search=tool']);
  expect(listRequests).toHaveLength(2);

  const link = page.getByRole('link', { name: /Download/ });
  await expect(link).toHaveAttribute('href', new RegExp(`/api/v1/repo/download/${fileId}$`));
  expect(await link.getAttribute('href')).not.toContain('/api/v1/api/v1');
  await page.getByRole('button', { name: /Copy URL/ }).click();
  const copied = await page.evaluate(() => (window as unknown as { __copied?: string }).__copied ?? '');
  expect(copied).toMatch(new RegExp(`/api/v1/repo/download/${fileId}$`));
  expect(copied).not.toContain('/api/v1/api/v1');
});
