import { test, expect } from '@playwright/test';

// A dialog's overlay can no longer lie on top of the dialog: the content is rendered inside its overlay (one portal).

test('dialogs lie inside their own overlay: the content of an app dialog is what the mouse hits', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/users', { waitUntil: 'domcontentloaded' });
  for (let round = 0; round < 2; round += 1) {
    await page.getByRole('button', { name: 'Create User' }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible();
    // one portal: the overlay is the dialog's parent, so it can never be mounted on top of it
    expect(await dialog.evaluate((d) => d.parentElement?.matches('.fixed.inset-0[data-state="open"]'))).toBe(true);
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
  }
});
