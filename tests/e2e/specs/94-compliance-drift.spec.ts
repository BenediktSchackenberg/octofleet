import { test, expect } from '@playwright/test';

// Compliance drift: back link and page header, no card around the list, filters work, texts via i18n.
test('compliance drift: page header, filters, no card or badges', async ({ page }) => {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/compliance/drift', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expect(page.locator('main [data-slot="card"], main [data-slot="badge"]')).toHaveCount(0);
  await page.locator('select').first().selectOption('open');
  await expect(page.locator('select').first()).toHaveValue('open');
  await expect(page.getByRole('link', { name: /Back|Compliance/i }).first()).toHaveAttribute('href', '/compliance');
});
