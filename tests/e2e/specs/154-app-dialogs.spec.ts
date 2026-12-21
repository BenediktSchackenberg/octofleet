import { test, expect, type Page } from '@playwright/test';
import { API_URL, getAuthHeaders, answerConfirm, clickOnTop, noNativeDialogs } from './helpers';

// No native browser popup any more (window.confirm / alert / prompt): every question is the app's confirm dialog
// (components/ui/confirm-dialog.tsx). Its title names the action and the object, a destructive action has the red
// button, Cancel has the focus, Escape and Cancel change nothing, and its buttons take a mouse click (no force) - also
// after other dialogs of the page were opened and closed (the dialog lies inside its own overlay).

async function english(page: Page) {
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  noNativeDialogs(page);
}

/** The dialog is open with Cancel focused (Enter would cancel), the confirm button red for `danger` */
async function opened(page: Page, testId: string, title: string | RegExp, danger: boolean) {
  const dialog = page.getByTestId(testId);
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole('heading')).toHaveText(title);
  await expect(dialog.getByTestId(`${testId}-cancel`)).toBeFocused();
  await expect(dialog.getByTestId(`${testId}-confirm`)).toHaveAttribute('data-variant', danger ? 'destructive' : 'default');
  return dialog;
}

test('dialogs lie inside their own overlay: the content of an app dialog is what the mouse hits', async ({ page }) => {
  await english(page);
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

test('Tasks: approve and reject a waiting agent in the app dialog, by mouse; Escape and Cancel change nothing', async ({ page, request }) => {
  const stamp = Date.now();
  const register = async (hostname: string) => {
    const res = await request.post(`${API_URL}/api/v1/nodes/register`, {
      data: { hostname, osName: 'Ubuntu 26.04 LTS', agentVersion: '0.5.40-linux', machineId: `${hostname}-machine` },
    });
    expect(res.ok()).toBeTruthy();
  };
  const toApprove = `e2e-dlg-approve-${stamp}`;
  const toReject = `e2e-dlg-reject-${stamp}`;
  // the title names the agent with the address it registered from: "Reject the agent <host> (<ip>)?"
  const named = (verb: string, hostname: string) => new RegExp(`^${verb} the agent ${hostname} \\(\\S+\\)\\?$`);
  await register(toApprove);
  await register(toReject);
  await english(page);
  await page.goto('/tasks?tab=approvals', { waitUntil: 'domcontentloaded' });
  const row = (hostname: string) => page.locator('tr', { has: page.getByText(hostname, { exact: true }) });
  await expect(row(toReject)).toHaveCount(1);

  // Escape: nothing happens
  await row(toReject).getByRole('button', { name: 'Reject' }).click();
  const reject = await opened(page, 'pending-reject-confirm', named('Reject', toReject), true);
  await expect(reject).toContainText('it can register again later');
  await page.keyboard.press('Escape');
  await expect(reject).toHaveCount(0);
  // Enter right after opening: Cancel has the focus, nothing happens
  await row(toApprove).getByRole('button', { name: 'Approve' }).click();
  await opened(page, 'pending-approve-confirm', named('Approve', toApprove), false);
  await page.keyboard.press('Enter');
  await expect(page.getByTestId('pending-approve-confirm')).toHaveCount(0);
  // Cancel by mouse: nothing happens
  await row(toReject).getByRole('button', { name: 'Reject' }).click();
  await answerConfirm(page, 'pending-reject-confirm', false);
  await expect(row(toReject)).toHaveCount(1);
  await expect(row(toApprove)).toHaveCount(1);

  // after three dialogs opened and closed: the confirm buttons take the mouse
  await row(toReject).getByRole('button', { name: 'Reject' }).click();
  await answerConfirm(page, 'pending-reject-confirm', true, named('Reject', toReject));
  await expect(row(toReject)).toHaveCount(0);
  await row(toApprove).getByRole('button', { name: 'Approve' }).click();
  await answerConfirm(page, 'pending-approve-confirm', true, named('Approve', toApprove));
  await expect(row(toApprove)).toHaveCount(0);
});

test('Retention: Activate retention asks in the app dialog; only its red button saves', async ({ page }) => {
  let item = {
    category: 'security_events', table: 'events_normalized', keep_days: 30,
    compress_after_days: 7, legal_hold: false, management_enabled: false,
    default_keep_days: 30, default_compress_after_days: 7, applied: false,
    size_bytes: 0, oldest: null, jobs: [],
  };
  const writes: Record<string, unknown>[] = [];
  await page.route('**/api/v1/retention**', async (route) => {
    if (route.request().method() === 'PUT') {
      const body = route.request().postDataJSON();
      writes.push(body);
      item = { ...item, ...body, applied: true };
      await route.fulfill({ json: item });
    } else {
      await route.fulfill({ json: { retention: [item] } });
    }
  });
  await english(page);
  await page.goto('/settings/retention');
  const activate = page.getByRole('button', { name: 'Activate retention', exact: true });
  await page.locator('input[type="number"]').first().fill('45');

  await activate.click();
  const dialog = await opened(page, 'retention-activate-confirm', 'Activate retention for Security Events (45 days)?', true);
  await expect(dialog).toContainText('Older data may be permanently deleted by the next run.');
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await activate.click();
  await answerConfirm(page, 'retention-activate-confirm', false);
  expect(writes).toHaveLength(0);

  await activate.click();
  await answerConfirm(page, 'retention-activate-confirm', true, 'Activate retention for Security Events (45 days)?');
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0]).toMatchObject({ keep_days: 45, management_enabled: true });
});

test('Users: Delete names the user; Cancel keeps it, the red button deletes it - after the create dialog was used', async ({ page, request }) => {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const username = `e2e-dlg-user-${Date.now()}`;
  expect((await request.post(`${API_URL}/api/v1/users`, { headers, data: { username, password: `Dlg-${Date.now()}-x9!` } })).ok()).toBeTruthy();
  await english(page);
  await page.goto('/users', { waitUntil: 'domcontentloaded' });
  const row = page.getByRole('row', { name: new RegExp(username) });
  await expect(row).toHaveCount(1);

  // another dialog of the page, opened and closed twice
  for (let round = 0; round < 2; round += 1) {
    await page.getByRole('button', { name: 'Create User' }).click();
    await expect(page.getByRole('dialog')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toHaveCount(0);
  }

  await row.getByRole('button', { name: `Delete ${username}` }).click();
  await opened(page, 'user-delete-confirm', `Delete the user ${username}?`, true);
  await answerConfirm(page, 'user-delete-confirm', false);
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(row).toHaveCount(1);

  await row.getByRole('button', { name: `Delete ${username}` }).click();
  await answerConfirm(page, 'user-delete-confirm', true, `Delete the user ${username}?`);
  await expect(row).toHaveCount(0);
  const users = await (await request.get(`${API_URL}/api/v1/users`, { headers })).json();
  expect(JSON.stringify(users)).not.toContain(username);
});

test('Discovered (PXE registry): Delete names the MAC; Escape and Cancel keep it, the red button removes it', async ({ page, request }) => {
  const hex = () => Math.floor(Math.random() * 256).toString(16).padStart(2, '0').toUpperCase();
  const mac = `02:D1:${hex()}:${hex()}:${hex()}:01`;
  const hostname = `e2e-dlg-pxe-${mac.replace(/:/g, '').toLowerCase()}`;
  expect((await request.post(`${API_URL}/api/v1/discovered-systems/register`, {
    data: { mac_address: mac, hostname, boot_mode: 'UEFI', manufacturer: 'Contoso', model: 'Test Box' },
  })).ok()).toBeTruthy();
  await english(page);
  // Fleet -> Discovered, the PXE registry's rows (the old Discovered systems page leads here)
  await page.goto(`/discovered?source=pxe&search=${hostname}`, { waitUntil: 'domcontentloaded' });
  const row = page.getByTestId(/^discovered-row-/).filter({ hasText: hostname });
  await expect(row).toHaveCount(1);
  const title = new RegExp(`^Remove ${mac} from the PXE registry\\?`, 'i');
  const askDelete = async () => {
    await row.getByTestId('discovered-more').click();
    await page.getByTestId('discovered-menu-delete').click();
  };

  await askDelete();
  const dialog = await opened(page, 'discovered-delete-confirm', title, true);
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await askDelete();
  await answerConfirm(page, 'discovered-delete-confirm', false);
  await expect(row).toHaveCount(1);

  await askDelete();
  await clickOnTop(page, page.getByTestId('discovered-delete-confirm-confirm'));
  await expect(row).toHaveCount(0);
  const headers = await getAuthHeaders();
  const left = await (await request.get(`${API_URL}/api/v1/discovered-systems?limit=500`, { headers })).json();
  expect(JSON.stringify(left)).not.toContain(mac);
});
