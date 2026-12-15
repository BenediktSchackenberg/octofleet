import { test, expect } from '@playwright/test';

// Admin > Settings: the settings pages in groups by topic, groups and pages alphabetical; Appearance
// and System are groups too; texts via i18n (no German on an English page), the theme choice; no
// enrollment-token box (its routes are stubs). Every page opened from Settings has the same back
// link, and the sidebar lists each page in one place only.
test('settings: groups sorted, theme choice, no stub token box', async ({ page }) => {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/settings', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible();

  const groups = ['Access', 'Appearance', 'Deployment', 'Logs and retention', 'Notifications', 'System', 'Vulnerabilities'];
  await expect(page.locator('main h2')).toHaveText(groups);
  for (const gone of ['Settings pages', 'Integrations']) {
    await expect(page.getByRole('heading', { name: gone, exact: true })).toHaveCount(0);
  }
  // pages inside a group alphabetical, Audit with the logs
  await expect(page.getByRole('region', { name: 'Access' }).getByRole('link')).toHaveText([/^API keys/, /^Enrollment tokens/, /^Security/, /^Users/]);
  await expect(page.getByRole('region', { name: 'Logs and retention' }).getByRole('link')).toHaveText([/^Audit/, /^Logging/, /^Retention/]);

  const text = await page.locator('main').innerText();
  expect(text).not.toMatch(/Einstellungen|Gerät hinzufügen|Wartungsfenster/);
  expect(text.match(/\p{Extended_Pictographic}/gu) ?? []).toEqual([]);
  await expect(page.getByRole('radiogroup', { name: 'Theme' }).getByRole('radio')).toHaveCount(3);
  await expect(page.getByRole('heading', { name: 'Enrollment tokens' })).toHaveCount(0);

  // one place per page: Users, API keys, Logging, Alerts are not repeated in the sidebar
  const nav = page.getByRole('navigation').first();
  for (const name of ['Users', 'API Keys', 'Logging', 'Retention', 'Alerts']) {
    await expect(nav.getByRole('link', { name, exact: true })).toHaveCount(0);
  }
});

test('settings: the same back link on the pages opened from Settings; NVD key under API keys', async ({ page }) => {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  for (const path of ['/users', '/api-keys', '/audit', '/alerts', '/settings/logging', '/settings/retention', '/settings/security']) {
    await page.goto(path, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('main').getByRole('link', { name: 'Settings', exact: true }), path).toHaveAttribute('href', '/settings');
  }
  await page.goto('/api-keys', { waitUntil: 'domcontentloaded' });
  await expect(page.getByText('Keys Octofleet uses')).toBeVisible();
  await expect(page.getByLabel(/NVD API key/)).toBeVisible();
});
