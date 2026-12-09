import { test, expect, type Page } from '@playwright/test';

// Add Device -> Windows -> MSI: the way GPO, Intune and ConfigMgr deploy the agent. The command
// carries the same server URL and key as the other tabs, the key masked on screen and copied in full.
const KEY = process.env.TEST_API_KEY || 'ci-test-api-key';
const MSI = 'OctofleetAgent-v0.9.6.msi';
const SHA = 'a3f1c2d4e5b60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90';

async function openMsiTab(page: Page) {
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/nodes', { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: /add device/i }).first().click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('install-script'); // the onboarding data is loaded
  await dialog.getByRole('tab', { name: 'MSI' }).click();
  return dialog;
}

async function copiedText(page: Page, dialog: ReturnType<Page['getByRole']>) {
  await dialog.getByRole('button', { name: /^copy$/i }).first().click();
  await expect(dialog.getByRole('button', { name: /^copied$/i }).first()).toBeVisible();
  return page.evaluate(() => navigator.clipboard.readText());
}

test('Add Device MSI: msiexec command with the server URL, key masked on screen and copied in full', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  const dialog = await openMsiTab(page);
  const command = dialog.locator('pre').filter({ hasText: 'msiexec' });
  await expect(command).toContainText('msiexec /i ');
  await expect(command).toContainText('API_KEY=••••••••••••');
  await expect(command).not.toContainText(KEY);
  await expect(dialog).not.toContainText(KEY);

  const copied = await copiedText(page, dialog);
  expect(copied).toMatch(/^msiexec \/i \S+\.msi SERVER_URL=https?:\/\/\S+ API_KEY=\S+ \/qn \/l\*v C:\\Windows\\Temp\\octofleet-install\.log$/);
  expect(copied).toContain(`API_KEY=${KEY} `);

  // the same server URL as the automatic install
  const url = copied.match(/SERVER_URL=(\S+)/)![1];
  await expect(command).toContainText(`SERVER_URL=${url} `);
  await dialog.getByRole('tab', { name: /automatic/i }).click();
  await expect(dialog.locator('pre').first()).toContainText(`irm ${url}/api/v1/onboarding/install-script`);
});

test('Add Device MSI: a server without an MSI shows a hint instead of a download link', async ({ page }) => {
  // the CI stack has no agent-releases folder: /latest?package=msi answers 404
  const dialog = await openMsiTab(page);
  await expect(dialog.getByTestId('msi-none')).toContainText('No MSI published on this server yet.');
  await expect(dialog.getByRole('link', { name: 'GitHub Releases' })).toHaveAttribute('href', /github\.com\/BenediktSchackenberg\/octofleet\/releases/);
  await expect(dialog.locator('a[href*="/agent/releases/download/"]')).toHaveCount(0);
  await expect(dialog.locator('pre').filter({ hasText: 'msiexec' })).toContainText('msiexec /i OctofleetAgent-vX.Y.Z.msi ');
  await expect(dialog.getByRole('link', { name: /installer\/README\.md/ })).toHaveAttribute('href',
    'https://github.com/BenediktSchackenberg/octofleet/blob/main/installer/README.md#deployment');
});

test('Add Device MSI: the published MSI is offered for download with version and SHA-256', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.route(/\/api\/v1\/agent\/releases\/latest\?package=msi$/, (route) => route.fulfill({ json: {
    tag_name: 'v0.9.6', name: 'v0.9.6', source: 'octofleet-server', assets: [
      { name: MSI, size: 1000, browser_download_url: `http://backend:8080/api/v1/agent/releases/download/${MSI}` },
      { name: `${MSI}.sha256.txt`, size: 64, browser_download_url: `http://backend:8080/api/v1/agent/releases/download/${MSI}.sha256.txt` },
    ] } }));
  await page.route(`**/api/v1/agent/releases/download/${MSI}.sha256.txt`, (route) =>
    route.fulfill({ body: `${SHA.toUpperCase()}  ${MSI}\n`, contentType: 'text/plain' }));
  const dialog = await openMsiTab(page);

  const link = dialog.getByRole('link', { name: MSI });
  await expect(link).toHaveAttribute('href', new RegExp(`/api/v1/agent/releases/download/${MSI.replace(/\./g, '\\.')}$`));
  await expect(dialog).toContainText('Version 0.9.6');
  await expect(dialog).toContainText(SHA);
  await expect(dialog.getByTestId('msi-none')).toHaveCount(0);
  expect(await copiedText(page, dialog)).toMatch(new RegExp(`^msiexec /i ${MSI.replace(/\./g, '\\.')} SERVER_URL=`));
});

test('Add Device MSI: a ";" in the server URL is pointed out', async ({ page }) => {
  await page.route('**/api/v1/onboarding/install-command', (route) => route.fulfill({ json: {
    command: '$env:OCTOFLEET_API_URL="http://octo.example.com/a;b"; irm http://octo.example.com/a;b/api/v1/onboarding/install-script | iex',
    apiUrl: 'http://octo.example.com/a;b', apiKey: 'synthetic-key' } }));
  const dialog = await openMsiTab(page);
  await expect(dialog).toContainText('contains ";"');
  await expect(dialog).not.toContainText('synthetic-key');
});
