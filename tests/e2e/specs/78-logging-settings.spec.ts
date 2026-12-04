import { test, expect } from '@playwright/test';

// Admin > Logging: a section on the page margin (no centred dark box), the level can be changed and
// saved, and the component table is the shared table.
test('logging settings: section layout, change and save the level', async ({ page, request }) => {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/settings/logging', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Backend log' })).toBeVisible();
  await expect(page.locator('main .bg-zinc-950, main .max-w-3xl.mx-auto')).toHaveCount(0);
  const level = page.locator('select').first();
  const before = await level.inputValue();
  const other = before === 'debug' ? 'info' : 'debug';
  await level.selectOption(other);
  await page.getByRole('button', { name: 'Save' }).click();
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.locator('select').first()).toHaveValue(other);
  // put it back
  await page.locator('select').first().selectOption(before);
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('button', { name: 'Save' })).toBeDisabled();
});
