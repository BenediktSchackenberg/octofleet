import { test, expect } from '@playwright/test';

// Admin > Settings: sections instead of boxes and link tiles, texts via i18n (no German on an
// English page), the theme choice; no enrollment-token box (its routes are stubs).
test('settings: sections, theme choice, no stub token box', async ({ page }) => {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/settings', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible();
  for (const name of ['Settings pages', 'Appearance', 'Integrations', 'System']) {
    await expect(page.getByRole('heading', { name, exact: true })).toBeVisible();
  }
  const text = await page.locator('main').innerText();
  expect(text).not.toMatch(/Einstellungen|Gerät hinzufügen|Wartungsfenster/);
  expect(text.match(/\p{Extended_Pictographic}/gu) ?? []).toEqual([]);
  await expect(page.getByRole('radiogroup', { name: 'Theme' }).getByRole('radio')).toHaveCount(3);

  // the stub enrollment-token box is gone (the server stores no tokens)
  await expect(page.getByRole('heading', { name: 'Enrollment tokens' })).toHaveCount(0);
});
