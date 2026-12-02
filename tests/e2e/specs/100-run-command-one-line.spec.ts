import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Jobs -> New job -> "Run a command" sends the command line as typed, one string: the agents run a string
// in a shell (Windows: PowerShell, Linux: bash -c). The dialog split it at spaces into an argument list, and
// the Windows agent then started "Get-Service" as a program.
test('Run a command: the command line is sent and stored as one string', async ({ page, request }) => {
  const hostname = `e2e-runcmd-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers, data: { hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Standard' } } },
  })).ok()).toBeTruthy();

  await page.goto('/jobs', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/jobs?target=${hostname}`, { waitUntil: 'domcontentloaded' });
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByTestId('job-device')).toContainText(hostname);
  await expect(dialog.getByText('Runs in PowerShell on Windows nodes and in bash on Linux nodes.')).toBeVisible();

  // quotes, a pipe and two spaces in a row: nothing may be split, trimmed inside or re-quoted
  const line = 'Get-Service -Name "wuauserv"  | Select-Object Status';
  const name = `E2E run command ${Date.now()}`;
  await dialog.getByLabel('Name (optional)').fill(name);
  await dialog.getByLabel('Command', { exact: true }).fill(line);
  const posted = page.waitForRequest((r) => r.method() === 'POST' && new URL(r.url()).pathname === '/api/v1/jobs');
  await dialog.getByRole('button', { name: 'Create job' }).click();
  const body = (await posted).postDataJSON();
  expect(body.commandType).toBe('run');
  expect(body.commandData.command).toBe(line);

  // the server stores it unchanged
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f-]{36}$/);
  const jobId = page.url().split('/').pop();
  const job = await (await request.get(`${API_URL}/api/v1/jobs/${jobId}`, { headers })).json();
  expect(job.command_data.command).toBe(line);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(name);
});
