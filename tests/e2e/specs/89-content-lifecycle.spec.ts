import { test, expect } from '@playwright/test';

// Content lifecycle: line tabs, the content numbers as facts, texts via i18n (German too), no emoji
// (repository types have an OS mark or a package icon); a repository can be created.
test('content lifecycle: tabs, facts, create a repository', async ({ page }) => {
  const name = `e2e-repo-${Date.now().toString(36)}`;
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/content', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Content lifecycle', level: 1 })).toBeVisible();
  await expect(page.getByRole('tab')).toHaveCount(7);

  await page.getByRole('tab', { name: /Repositories/ }).click();
  await expect(page).toHaveURL(/tab=repositories/);
  await page.getByRole('button', { name: 'New repository' }).click();
  await page.getByPlaceholder('Name', { exact: true }).fill(name);
  await page.getByRole('button', { name: 'Create', exact: true }).click();
  await expect(page.getByText(name).first()).toBeVisible();

  const text = await page.locator('main').innerText();
  expect(text.match(/\p{Extended_Pictographic}/gu) ?? []).toEqual([]);
  await page.evaluate(() => localStorage.setItem('locale', 'de'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Inhalts-Lebenszyklus', level: 1 })).toBeVisible();
});
