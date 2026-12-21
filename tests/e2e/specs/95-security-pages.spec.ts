import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders, answerConfirm } from './helpers';

async function english(page: import('@playwright/test').Page, path: string) {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto(path, { waitUntil: 'domcontentloaded' });
}

// Secure > Overview: the numbers once as fact groups (no tiles), the set-up links as one list.
test('security overview: sections with facts, links to the lists', async ({ page }) => {
  await english(page, '/security');
  await expect(page.getByRole('heading', { name: 'Security overview', level: 1 })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Activity' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Last 24 hours' })).toBeVisible();
  await expect(page.getByRole('link', { name: /Monitoring profiles/ })).toHaveAttribute('href', '/security/profiles');
  await expect(page.getByRole('link', { name: /Behavior rules/ })).toHaveAttribute('href', '/security/rules');
  // German follows the language setting (texts through i18n)
  await page.evaluate(() => localStorage.setItem('locale', 'de'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Sicherheitsübersicht', level: 1 })).toBeVisible();
});

// Secure > Behavior rules: create a rule in the form, it is listed in the shared table, delete it.
test('behavior rules: create, list in the table, bad JSON stays in the form, delete', async ({ page, request }) => {
  const name = `e2e-rule-${Date.now().toString(36)}`;
  await english(page, '/security/rules');
  await expect(page.getByRole('heading', { name: 'Behavior rules', level: 1 })).toBeVisible();

  await page.getByRole('button', { name: 'New rule' }).click();
  await page.getByLabel('Name', { exact: true }).fill(name);
  await page.getByLabel('Severity').selectOption('high');
  await page.getByLabel('Conditions (JSON)').fill('{not json');
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'JSON object' })).toBeVisible();
  await page.getByLabel('Conditions (JSON)').fill('{"eventType":"file.deleted","threshold":100}');
  await page.getByRole('button', { name: 'Save' }).click();

  const row = page.getByRole('row', { name: new RegExp(name) });
  await expect(row).toContainText('High');
  await expect(row).toContainText('Threshold');
  await row.getByRole('button', { name: `Delete ${name}` }).click();
  await answerConfirm(page, 'security-rule-delete-confirm', true, `Delete the rule "${name}"?`);
  await expect(page.getByRole('row', { name: new RegExp(name) })).toHaveCount(0);

  const rules = await (await request.get(`${API_URL}/api/v1/security/rules`, { headers: await getAuthHeaders() })).json();
  expect(rules.rules.some((r: { name: string }) => r.name === name)).toBeFalsy();
});
