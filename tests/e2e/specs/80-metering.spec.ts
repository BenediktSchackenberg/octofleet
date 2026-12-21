import { test, expect } from '@playwright/test';
import { answerConfirm } from './helpers';

// Software metering: line tabs kept in the URL, the shared table, a labelled form, texts via i18n.
test('metering: tabs in the URL, catalog entry added and listed, no emoji', async ({ page }) => {
  const name = `E2E Metered App ${Date.now().toString(36)}`;
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/metering', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Software metering and licences', level: 1 })).toBeVisible();
  await expect(page.getByRole('tab', { name: /Overview/ })).toHaveAttribute('aria-selected', 'true');

  await page.getByRole('tab', { name: /Software catalog/ }).click();
  await expect(page).toHaveURL(/tab=catalog/);
  await page.getByRole('button', { name: 'Add entry' }).click();
  await page.getByLabel('Software', { exact: true }).fill(name);
  await page.getByLabel('Publisher').fill('Contoso');
  await page.getByRole('button', { name: 'Save' }).click();
  await page.getByRole('searchbox', { name: 'Search the catalog' }).fill(name);
  await expect(page.getByRole('row', { name: new RegExp(name) })).toContainText('Contoso');

  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('tab', { name: /Software catalog/ })).toHaveAttribute('aria-selected', 'true');
  await page.getByRole('searchbox', { name: 'Search the catalog' }).fill(name);
  await page.getByRole('button', { name: `Delete ${name}` }).click();
  await answerConfirm(page, 'catalog-delete-confirm', true, `Delete the catalog entry ${name}`);
  await expect(page.getByRole('row', { name: new RegExp(name) })).toHaveCount(0);
  const text = await page.locator('main').innerText();
  expect(text.match(/\p{Extended_Pictographic}/gu) ?? []).toEqual([]);
});
