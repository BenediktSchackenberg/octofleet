import { test, expect } from '@playwright/test';

// Auto-fix: the numbers as facts, line tabs, state tabs with counts, a check-only run shows its
// result as facts (no alert()), texts via i18n.
test('auto-fix: facts, tabs and a check-only run', async ({ page }) => {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/remediation', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Auto-fix', level: 1 })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Jobs', exact: true })).toBeVisible();
  await expect(page.getByRole('tablist', { name: 'State' }).getByRole('tab', { name: /^All/ })).toHaveAttribute('aria-selected', 'true');

  page.on('dialog', () => { throw new Error('no alert() expected'); });
  await page.getByRole('button', { name: 'Check only' }).click();
  await expect(page.getByRole('heading', { name: 'Check result (nothing created)' })).toBeVisible();

  await page.getByRole('tab', { name: /Packages/ }).click();
  await expect(page).toHaveURL(/tab=packages/);
  await expect(page.getByRole('heading', { name: 'Fix packages' })).toBeVisible();
  const text = await page.locator('main').innerText();
  expect(text.match(/\p{Extended_Pictographic}/gu) ?? []).toEqual([]);
});
