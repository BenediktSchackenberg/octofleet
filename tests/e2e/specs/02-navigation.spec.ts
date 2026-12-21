import { test, expect } from '@playwright/test';

// Tests skip gracefully if not authenticated

test.describe('Navigation & Pages', () => {
  const corePages = [
    { path: '/', name: 'Dashboard' },
    { path: '/nodes', name: 'Nodes' },
    { path: '/groups', name: 'Groups' },
    { path: '/jobs', name: 'Jobs' },
    { path: '/packages', name: 'Packages' },
    { path: '/settings', name: 'Settings' },
  ];

  for (const p of corePages) {
    test(`should load ${p.name} page`, async ({ page }) => {
      await page.goto(p.path, { waitUntil: 'domcontentloaded' });
      
      // If redirected to login, skip this test
      if (page.url().includes('/login')) {
        test.skip(true, 'Not authenticated - skipping page load test');
        return;
      }
      
      // Check page loaded (has some content)
      const bodyContent = await page.locator('body').textContent();
      expect(bodyContent?.length || 0).toBeGreaterThan(0);
    });
  }

  test('should navigate between pages', async ({ page }) => {
    await page.goto('/', { waitUntil: 'domcontentloaded' });
    await expect(page).not.toHaveURL(/\/login/);
    // the sidebar is rendered after hydration: wait for its link (isVisible() does not wait - this test used to skip)
    const nodes = page.locator('nav a[href="/nodes"]').first();
    await expect(nodes).toBeVisible({ timeout: 15_000 });
    await nodes.click();
    await expect(page).toHaveURL(/\/nodes$/, { timeout: 10_000 });
  });
});
