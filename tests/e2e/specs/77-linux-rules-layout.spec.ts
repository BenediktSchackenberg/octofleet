import { test, expect } from '@playwright/test';

// Linux approval rules: the totals are facts (no tiles), notes are one line with an icon, no emoji.
test('linux approval rules: totals as facts, no tiles, no emoji', async ({ page }) => {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/patches/linux-rules', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Linux approval rules' })).toBeVisible();
  const totals = page.locator('div', { has: page.getByRole('heading', { name: 'Approved by the enabled rules now' }) }).last();
  await expect(totals.locator('dl > div')).toHaveCount(4);
  await expect(page.locator('main div.rounded-lg.border.bg-card')).toHaveCount(0);
  const text = await page.locator('main').innerText();
  expect(text.match(/\p{Extended_Pictographic}/gu) ?? []).toEqual([]);
});
