import { test, expect, type Page } from '@playwright/test';
import * as fs from 'fs';

// The Export menu downloads each type in each format with the session's token (sent as a header, never
// in the URL). A new tab sent no header and saved "Authentication required" as the CSV file.
const TYPES = [
  { type: 'nodes', excel: true },
  { type: 'software', excel: true },
  { type: 'vulnerabilities', excel: true },
  { type: 'jobs', excel: true },
  { type: 'compliance', excel: false },
];

async function openMenu(page: Page, item: string) {
  // the button works once the page is hydrated: open the menu until the item shows
  await expect(async () => {
    if (!(await page.getByTestId(item).isVisible())) await page.getByRole('button', { name: 'Export', exact: true }).click();
    await expect(page.getByTestId(item)).toBeVisible({ timeout: 1000 });
  }).toPass({ timeout: 15000 });
}

test('Export menu: every type and format downloads a file, not an error page', async ({ browser }) => {
  test.setTimeout(120000);
  const urls: string[] = [];
  for (const { type, excel } of TYPES) {
    // one page per type: Chromium allows only so many downloads from one page without asking
    const page = await browser.newPage({ storageState: './auth-state.json' });
    page.on('request', (r) => { if (r.url().includes('/api/v1/export/')) urls.push(r.url()); });
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    await page.goto('/', { waitUntil: 'domcontentloaded' });
    for (const format of ['csv', 'json', ...(excel ? ['excel'] : [])]) {
      const item = `export-${type}-${format}`;
      await openMenu(page, item);
      const [download] = await Promise.all([
        page.waitForEvent('download', { timeout: 15000 }),
        page.getByTestId(item).click(),
      ]);
      const body = fs.readFileSync((await download.path())!);
      const text = body.toString('utf8');
      expect(text, `${type} ${format}`).not.toContain('Authentication required');
      expect(text, `${type} ${format}`).not.toContain('"detail"');
      if (format === 'csv') {
        expect(download.suggestedFilename()).toBe(`${type}.csv`);
        // a header row with the column names
        expect(text.split('\n')[0].length, `${type} csv header`).toBeGreaterThan(5);
      } else if (format === 'json') {
        expect(Array.isArray(JSON.parse(text)), `${type} json`).toBeTruthy();
      } else {
        expect(download.suggestedFilename()).toMatch(/\.xlsx$/);
        expect(body.subarray(0, 2).toString('latin1'), `${type} xlsx is a zip`).toBe('PK');
      }
    }
    await page.close();
  }
  expect(urls.length).toBe(14);
  for (const url of urls) expect(url).not.toMatch(/token|apikey|api_key/i);
});
