import { test, expect, type Page } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The roles tab of the users page and the role editor follow the selected language (#188):
// buttons, labels, the role cards, and each permission's label and description. The permission
// IDs (jobs:create …) stay as they are - they are API values, kept in data-permission and the
// tooltip. The test creates the custom role it opens and removes it afterwards.

const ROLE = `e2e-i18n-roles-${Date.now()}`;
// seven permissions: the card shows six and "+1 more"
const PERMISSIONS = ['nodes:read', 'nodes:reboot', 'jobs:read', 'jobs:create', 'groups:read', 'alerts:read', 'audit:read'];
let roleId = '';

test.beforeAll(async ({ request }) => {
  const res = await request.post(`${API_URL}/api/v1/roles`, {
    headers: await getAuthHeaders(),
    data: { name: ROLE, description: '', permissions: PERMISSIONS },
  });
  expect(res.ok(), await res.text()).toBeTruthy();
  roleId = (await res.json()).id;
});

test.afterAll(async ({ request }) => {
  if (roleId) await request.delete(`${API_URL}/api/v1/roles/${roleId}`, { headers: await getAuthHeaders() });
});

async function openRoles(page: Page, locale: string) {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate((l) => localStorage.setItem('locale', l), locale);
  await page.goto('/users?tab=roles', { waitUntil: 'domcontentloaded' });
}

const text = {
  de: {
    create: 'Rolle erstellen', noDescription: 'Keine Beschreibung', more: '+1 weitere',
    name: 'Name *', description: 'Beschreibung', permissions: 'Berechtigungen', cancel: 'Abbrechen',
    edit: `Rolle bearbeiten: ${ROLE}`, permissionsCount: 'Berechtigungen (7)', save: 'Änderungen speichern',
    perms: {
      'nodes:reboot': { label: 'Neu starten', description: 'Nodes neu starten' },
      'jobs:create': { label: 'Erstellen', description: 'Jobs erstellen' },
      'hardware:read': { label: 'Hardware', description: 'Flottenweite Hardware-Ansichten' },
      'terminal:write': { label: 'Schreiben', description: 'Remote-Shell- und Bildschirmsitzungen starten und nutzen' },
    },
  },
  es: {
    create: 'Crear rol', noDescription: 'Sin descripción', more: '+1 más',
    name: 'Nombre *', description: 'Descripción', permissions: 'Permisos', cancel: 'Cancelar',
    edit: `Editar rol: ${ROLE}`, permissionsCount: 'Permisos (7)', save: 'Guardar cambios',
    perms: {
      'nodes:reboot': { label: 'Reiniciar', description: 'Reiniciar nodos' },
      'jobs:create': { label: 'Crear', description: 'Crear trabajos' },
      'hardware:read': { label: 'Hardware', description: 'Vistas de hardware de toda la flota' },
      'terminal:write': { label: 'Escribir', description: 'Iniciar y usar sesiones de shell y pantalla remotas' },
    },
  },
};

// The English texts the page showed before
const ENGLISH = ['Create Role', 'No description', 'Edit Role', 'Save Changes', 'Users with this role'];

for (const locale of ['de', 'es'] as const) {
  const s = text[locale];

  test(`roles tab and create dialog in ${locale}`, async ({ page }) => {
    await openRoles(page, locale);
    const main = page.locator('main');
    await expect(main.getByRole('button', { name: s.create })).toBeVisible();
    const card = main.locator('[data-slot="card"]').filter({ hasText: ROLE });
    await expect(card.getByText(s.noDescription)).toBeVisible();
    await expect(card.getByText(s.more, { exact: true })).toBeVisible();
    for (const english of ENGLISH) await expect(main.getByText(english)).toHaveCount(0);
    // "N roles" is the same word in Spanish
    if (locale === 'de') await expect(main.getByText(/^\d+ roles?$/)).toHaveCount(0);
    await expect(main.getByText(/\+\d+ more/)).toHaveCount(0);

    await main.getByRole('button', { name: s.create }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByRole('heading', { name: s.create })).toBeVisible();
    await expect(dialog.getByText(s.name, { exact: true })).toBeVisible();
    await expect(dialog.getByText(s.description, { exact: true })).toBeVisible();
    await expect(dialog.getByText(s.permissions, { exact: true })).toBeVisible();
    await expect(dialog.getByRole('button', { name: s.cancel })).toBeVisible();
    // permission labels and descriptions; the ID stays in data-permission and the tooltip
    for (const [id, p] of Object.entries(s.perms)) {
      const badge = dialog.locator(`[data-permission="${id}"]`);
      await expect(badge).toHaveText(p.label);
      await expect(badge).toHaveAttribute('title', `${p.description} (${id})`);
    }
    for (const english of ['Create Role', 'Permissions', 'Cancel', 'reboot', 'create', 'execute', 'deploy']) {
      await expect(dialog.getByText(english, { exact: true })).toHaveCount(0);
    }
  });

  test(`role editor in ${locale}`, async ({ page }) => {
    await openRoles(page, locale);
    await page.locator('main').getByText(ROLE, { exact: true }).click();
    const sheet = page.getByRole('dialog');
    await expect(sheet.getByText(s.edit)).toBeVisible();
    await expect(sheet.getByText(s.permissionsCount, { exact: true })).toBeVisible();
    await expect(sheet.getByRole('button', { name: s.save })).toBeVisible();
    await expect(sheet.locator('[data-permission="jobs:create"]')).toHaveText(s.perms['jobs:create'].label);
    for (const english of ['Edit Role', 'Save Changes', 'Permissions (7)']) {
      await expect(sheet.getByText(english)).toHaveCount(0);
    }
  });
}

test('the language picked in the menu stays after a reload', async ({ page }) => {
  await openRoles(page, 'de');
  const main = page.locator('main');
  await expect(main.getByRole('button', { name: text.de.create })).toBeVisible();
  // pick Spanish in the language menu of the top bar
  await page.locator('button[title="Sprache, Uhrzeit und Datum"]').hover();
  await page.getByRole('button', { name: 'Español' }).click();
  await expect(main.getByRole('button', { name: text.es.create })).toBeVisible();

  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(main.getByRole('button', { name: text.es.create })).toBeVisible();
  await expect(main.getByRole('button', { name: text.de.create })).toHaveCount(0);
  await main.getByText(ROLE, { exact: true }).click();
  const sheet = page.getByRole('dialog');
  await expect(sheet.getByText(text.es.edit)).toBeVisible();
  await expect(sheet.locator('[data-permission="nodes:reboot"]')).toHaveText(text.es.perms['nodes:reboot'].label);
});
