import { test, expect } from '@playwright/test';

// A mistyped address: the page says that it does not exist, and the dashboard's "Recently opened" does not offer it -
// also not when an earlier version had kept it.
test('an address without a page is not kept as recently opened', async ({ page }) => {
  const KEY = 'octofleet-recently-opened';
  const recent = () => page.evaluate((key) => (JSON.parse(localStorage.getItem(key) ?? '[]') as { href: string }[]).map((r) => r.href), KEY);
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/jobs', { waitUntil: 'domcontentloaded' });
  await expect.poll(recent).toContain('/jobs');
  await page.evaluate((key) => localStorage.setItem(key, JSON.stringify([{ href: '/no-such-page', timestamp: 1 },
    ...JSON.parse(localStorage.getItem(key) ?? '[]')])), KEY);

  await page.goto('/no-such-page', { waitUntil: 'domcontentloaded' });
  await expect(page.getByText('Page not found')).toBeVisible();
  await expect.poll(recent).not.toContain('/no-such-page');

  await page.getByRole('link', { name: 'To the dashboard' }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect.poll(recent).toContain('/');
  expect(await recent()).toContain('/jobs');
  expect(await recent()).not.toContain('/no-such-page');
});
