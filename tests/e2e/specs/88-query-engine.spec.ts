import { test, expect } from '@playwright/test';

// Query engine: line tabs, no boxes, texts via i18n; a query from the builder runs and lists rows.
test('query engine: run a query from the builder, tabs and texts', async ({ page }) => {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/query', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Query engine', level: 1 })).toBeVisible();
  await expect(page.getByRole('tab')).toHaveCount(7);
  await expect(page.getByRole('tab', { name: /Query builder/ })).toHaveAttribute('aria-selected', 'true');

  await page.getByRole('button', { name: 'Run query' }).click();
  await expect(page.getByText(/\d+ rows returned/)).toBeVisible();

  await page.getByRole('tab', { name: /History/ }).click();
  await expect(page.getByRole('heading', { name: 'Query history' })).toBeVisible();

  await page.evaluate(() => localStorage.setItem('locale', 'de'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Abfragen', level: 1 })).toBeVisible();
  const text = await page.locator('main').innerText();
  expect(text.match(/\p{Extended_Pictographic}/gu) ?? []).toEqual([]);
});

// The page sent `join` and `dir`, the server reads `joins` and `direction`: a template never joined and sorted the wrong way
test('query engine: a template runs with its join, filters and sort order', async ({ page }) => {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/query', { waitUntil: 'domcontentloaded' });
  await page.getByRole('tab', { name: /Templates/ }).click();
  await page.getByRole('button', { name: /Stopped services across fleet/ }).click();
  const request = page.waitForRequest((r) => r.url().endsWith('/query/execute'));
  await page.getByRole('button', { name: 'Run query' }).click();
  expect((await request).postDataJSON()).toMatchObject({
    from: 'services', joins: [{ table: 'nodes' }], orderBy: [{ field: 'name', direction: 'asc' }],
    where: [{ field: 'status', op: '=', value: 'Stopped' }, { field: 'start_type', op: '=', value: 'Auto' }],
  });
  await expect(page.getByText(/\d+ rows returned/)).toBeVisible();

  await page.getByRole('tab', { name: /Templates/ }).click();
  await page.getByRole('button', { name: /Node count by OS/ }).click();
  await page.getByRole('button', { name: 'Run query' }).click();
  await expect(page.getByRole('columnheader', { name: 'count' })).toBeVisible();
});
