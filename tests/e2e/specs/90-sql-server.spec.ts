import { test, expect } from '@playwright/test';

// SQL Server: line tabs (also inside Updates), no emoji, texts via i18n, the update states as
// coloured text instead of capitalised badges, no alert() (messages are toasts or one line).
test('sql server: tabs, updates view, translated texts, no emoji', async ({ page }) => {
  page.on('dialog', () => { throw new Error('no alert() expected'); });
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/sql', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'SQL Server', level: 1 })).toBeVisible();
  await expect(page.getByRole('tab', { name: /Configurations/ })).toHaveAttribute('aria-selected', 'true');
  await page.getByRole('tab', { name: /Updates/ }).click();
  await expect(page).toHaveURL(/tab=updates/);
  await expect(page.getByRole('tab', { name: 'Cumulative updates' })).toBeVisible();
  await page.getByRole('tab', { name: 'Compliance' }).click();
  const text = await page.locator('main').innerText();
  expect(text.match(/\p{Extended_Pictographic}/gu) ?? []).toEqual([]);
  await page.evaluate(() => localStorage.setItem('locale', 'es'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('tab', { name: /Configuraciones/ })).toBeVisible();
});
