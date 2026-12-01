import { test, expect } from '@playwright/test';

// Admin > Settings: sections instead of boxes and link tiles, texts via i18n (no German on an
// English page), the theme choice, and an enrollment token can be created and revoked.
test('settings: sections, theme choice, create and revoke an enrollment token', async ({ page }) => {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/settings', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible();
  for (const name of ['Settings pages', 'Appearance', 'Integrations', 'System', 'Enrollment tokens']) {
    await expect(page.getByRole('heading', { name, exact: true })).toBeVisible();
  }
  const text = await page.locator('main').innerText();
  expect(text).not.toMatch(/Einstellungen|Gerät hinzufügen|Wartungsfenster/);
  expect(text.match(/\p{Extended_Pictographic}/gu) ?? []).toEqual([]);
  await expect(page.getByRole('radiogroup', { name: 'Theme' }).getByRole('radio')).toHaveCount(3);

  const description = `e2e-token-${Date.now().toString(36)}`;
  await page.getByRole('button', { name: 'New token' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Description').fill(description);
  await dialog.getByRole('button', { name: 'Create token' }).click();
  await expect(dialog).toContainText('Token created.');
  await dialog.getByRole('button', { name: 'Close' }).first().click();
  const row = page.getByRole('row', { name: new RegExp(description) });
  await expect(row).toContainText('Active');
  page.once('dialog', (d) => d.accept());
  await row.getByRole('button', { name: 'Revoke' }).click();
  await expect(row).toContainText('Revoked');
});
