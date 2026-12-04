import { test, expect } from '@playwright/test';

// Services: line tabs with counts, the shared table instead of cards, the shared dialogs with
// labels, texts via i18n; a template and a service from it can be created.
test('services: create a template and a service, both listed in the shared table', async ({ page }) => {
  const tag = Date.now().toString(36);
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/services?tab=classes', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Services', level: 1 })).toBeVisible();
  await page.getByRole('button', { name: 'New template' }).click();
  await page.getByRole('dialog').getByLabel('Name').fill(`e2e-tpl-${tag}`);
  await page.getByRole('dialog').getByRole('button', { name: 'Create', exact: true }).click();
  await expect(page.getByRole('row', { name: new RegExp(`e2e-tpl-${tag}`) })).toContainText('Single node');

  await page.getByRole('tab', { name: /Services/ }).click();
  await page.getByRole('button', { name: 'New service' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Template').selectOption({ label: `e2e-tpl-${tag}` });
  await dialog.getByLabel('Name').fill(`e2e-svc-${tag}`);
  await dialog.getByRole('button', { name: 'Create', exact: true }).click();
  const row = page.getByRole('row', { name: new RegExp(`e2e-svc-${tag}`) });
  await expect(row).toContainText(`e2e-tpl-${tag}`);
  await expect(row.getByRole('link', { name: `e2e-svc-${tag}` })).toHaveAttribute('href', /\/services\/.+/);
  await expect(page.locator('main [data-slot="card"]')).toHaveCount(0);
});
