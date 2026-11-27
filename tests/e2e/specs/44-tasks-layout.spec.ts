import { test, expect } from '@playwright/test';

// The Tasks page in the style guide: the fleet's states (critical CVEs, findings, offline nodes) as one
// line each above the list - not as rows per node -, tabs with counts for what to act on, no count tiles,
// no Open buttons, no emojis. Old links to the former tabs open All.
test('Tasks: fleet state lines, tabs with counts, old tabs open All', async ({ page }) => {
  await page.goto('/tasks?tab=security', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.reload({ waitUntil: 'domcontentloaded' });

  await expect(page.getByRole('tab', { name: /^All/ })).toHaveAttribute('aria-selected', 'true');
  await expect(page).not.toHaveURL(/tab=security/);
  for (const tab of ['Approvals', 'Failed jobs', 'Failed remediations', 'Alerts not sent']) {
    await expect(page.getByRole('tab', { name: new RegExp(`^${tab} \\d+$`) })).toBeVisible();
  }

  const fleet = page.getByRole('heading', { name: 'Fleet state' }).locator('..');
  for (const label of ['Critical CVEs', 'Critical findings', 'Offline nodes']) {
    await expect(fleet.getByText(label, { exact: true })).toBeVisible();
  }
  // a state with something in it links to its page, else it says None
  const offline = fleet.locator('dl > div', { has: page.getByText('Offline nodes', { exact: true }) });
  await expect(offline).toContainText(/None|without contact/);
  if (await offline.getByRole('link').count()) await expect(offline.getByRole('link')).toHaveAttribute('href', '/nodes?status=offline');

  // states are not rows of the task list, and rows have no Open buttons
  await expect(page.locator('tbody tr', { hasText: 'Critical CVEs' })).toHaveCount(0);
  await expect(page.getByRole('link', { name: 'Open', exact: true })).toHaveCount(0);
  expect(await page.getByRole('main').innerText()).not.toMatch(/\p{Extended_Pictographic}/u);
});
