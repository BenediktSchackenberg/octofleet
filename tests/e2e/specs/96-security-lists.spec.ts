import { test, expect } from '@playwright/test';
import { answerConfirm } from './helpers';

async function english(page: import('@playwright/test').Page, path: string) {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto(path, { waitUntil: 'domcontentloaded' });
}

// Secure > Security policies: create in the labelled form, list in the shared table, disable, delete.
test('security policies: create, disable, delete in the shared table', async ({ page }) => {
  const name = `e2e-policy-${Date.now().toString(36)}`;
  await english(page, '/security/policies');
  await expect(page.getByRole('heading', { name: 'Security policies', level: 1 })).toBeVisible();
  await page.getByRole('button', { name: 'New policy' }).click();
  await page.getByLabel('Name', { exact: true }).fill(name);
  await page.getByLabel('Severity').selectOption('critical');
  await page.getByRole('button', { name: 'Create', exact: true }).click();
  const row = page.getByRole('row', { name: new RegExp(name) });
  await expect(row).toContainText('Critical');
  await expect(row).toContainText('Enabled');
  await row.getByRole('button', { name: 'Disable' }).click();
  await expect(row).toContainText('Disabled');
  await row.getByRole('button', { name: `Delete ${name}` }).click();
  await answerConfirm(page, 'security-policy-delete-confirm', true, `Delete the policy "${name}"?`);
  await expect(page.getByRole('row', { name: new RegExp(name) })).toHaveCount(0);
});

// Evidence and export -> Access audit: a new export is listed with the logged-in user, and the
// access audit shows it.
test('evidence export is recorded for the logged-in user and shows in the access audit', async ({ page }) => {
  await english(page, '/security/evidence');
  await expect(page.getByRole('heading', { name: 'Evidence and export', level: 1 })).toBeVisible();
  await page.getByRole('button', { name: 'New export' }).click();
  await expect(page.getByRole('row').nth(1)).toContainText('admin');
  await english(page, '/security/audit-log');
  await expect(page.getByRole('heading', { name: 'Access audit', level: 1 })).toBeVisible();
  await expect(page.getByRole('row', { name: /evidence_export/ }).first()).toContainText('admin');
});
