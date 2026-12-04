import { test, expect } from '@playwright/test';

// Provisioning admin > OS images: with no image the tab says so (it showed only the table header).
// The image list is answered empty here: other specs and the API tests leave images behind.
test('provisioning admin: an empty image list says so', async ({ page }) => {
  await page.route(/\/api\/v1\/provisioning\/images(\?|$)/, (route) =>
    route.request().method() === 'GET' ? route.fulfill({ json: [] }) : route.continue());
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/provisioning/admin?tab=images', { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('images-empty')).toContainText('No OS images yet');
  await expect(page.getByRole('button', { name: 'Add Image' })).toBeVisible();
  await expect(page.locator('table')).toHaveCount(0);
});
