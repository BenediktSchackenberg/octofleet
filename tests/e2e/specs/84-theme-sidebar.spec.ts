import { test, expect, type Page } from '@playwright/test';

const luminance = async (page: Page, selector: string) => page.evaluate((sel) => {
  // the computed colour may be oklch(): let a canvas turn it into sRGB pixels
  const c = getComputedStyle(document.querySelector(sel) as HTMLElement).backgroundColor;
  const ctx = document.createElement('canvas').getContext('2d')!;
  ctx.fillStyle = c;
  ctx.fillRect(0, 0, 1, 1);
  const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}, selector);

// The theme is a real choice: Light / Dark / System, applied before the first paint, the page
// background follows it (it was always dark), and the choice survives a reload.
test('theme: light, dark and system, applied before paint, remembered', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/tasks', { waitUntil: 'domcontentloaded' });
  // nothing chosen yet: System, here dark
  expect(await page.evaluate(() => document.documentElement.className)).toContain('dark');

  await page.getByTestId('theme-menu').hover();
  await page.getByRole('menuitemradio', { name: 'Light' }).click();
  await expect(page.locator('html')).toHaveClass(/(^|\s)light(\s|$)/);
  await expect(page.locator('html')).not.toHaveClass(/(^|\s)dark(\s|$)/);
  expect(await luminance(page, 'body')).toBeGreaterThan(200);

  // before any script of the app ran: the class is set by the inline <head> script
  const atDomContent = page.waitForEvent('domcontentloaded').then(() => page.evaluate(() => document.documentElement.className));
  await page.reload();
  expect(await atDomContent).toContain('light');

  await page.getByTestId('theme-menu').hover();
  await page.getByRole('menuitemradio', { name: 'Dark' }).click();
  await expect(page.locator('html')).toHaveClass(/(^|\s)dark(\s|$)/);
  expect(await luminance(page, 'body')).toBeLessThan(60);

  // System follows the operating system while the page is open
  await page.getByTestId('theme-menu').hover();
  await page.getByRole('menuitemradio', { name: 'System' }).click();
  await page.emulateMedia({ colorScheme: 'light' });
  await expect(page.locator('html')).toHaveClass(/(^|\s)light(\s|$)/);
});

// A page that is not restyled yet (fixed zinc colours) is light in the light theme too.
test('theme: an old-style page turns light in the light theme', async ({ page }) => {
  await page.addInitScript(() => { localStorage.setItem('locale', 'en'); localStorage.setItem('octofleet-theme', 'light'); });
  await page.goto('/content', { waitUntil: 'domcontentloaded' });
  await expect(page.locator('html')).toHaveClass(/light/);
  expect(await luminance(page, 'body')).toBeGreaterThan(200);
});

// The sidebar marks whole path segments: on /reports the Operate group is active, not Deploy
// (whose Repository is /repo), and only the most specific entry has aria-current.
test('sidebar: /reports marks Reports only, by whole path segments', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/reports', { waitUntil: 'domcontentloaded' });
  await expect(page.locator('[data-nav-group="Operate"]')).toHaveAttribute('data-active', 'true');
  await expect(page.locator('[data-nav-group="Deploy"]')).not.toHaveAttribute('data-active', 'true');
  const current = page.locator('nav a[aria-current="page"]');
  await expect(current).toHaveCount(1);
  await expect(current).toHaveAttribute('href', '/reports');

  await page.goto('/patches/explorer', { waitUntil: 'domcontentloaded' });
  const explorer = page.locator('nav a[aria-current="page"]');
  await expect(explorer).toHaveCount(1);
  await expect(explorer).toHaveAttribute('href', '/patches/explorer');
});
