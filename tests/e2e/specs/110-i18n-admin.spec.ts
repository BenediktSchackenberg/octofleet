import { test, expect, type Page } from '@playwright/test';

// The API keys page and the users list follow the selected language (#188).
// Texts that show without data: headings, subtitles, buttons, column headers and tabs.

async function openIn(page: Page, locale: string, path: string, dateOrder = 'dmy') {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(([l, o]) => {
    localStorage.setItem('locale', l);
    localStorage.setItem('dateOrder', o);
    localStorage.setItem('timeFormat', '24h');
  }, [locale, dateOrder]);
  await page.goto(path, { waitUntil: 'domcontentloaded' });
}

const apiKeys = {
  de: { title: 'API-Schlüssel', subtitle: 'API-Zugriffstoken verwalten', create: 'Schlüssel erstellen' },
  es: { title: 'Claves API', subtitle: 'Gestiona los tokens de acceso a la API', create: 'Crear clave' },
};

const users = {
  de: { title: 'Zugriffsverwaltung', subtitle: 'Benutzer, Rollen & Berechtigungen, Audit-Log', lastLogin: 'Letzte Anmeldung', create: 'Benutzer erstellen' },
  es: { title: 'Gestión de accesos', subtitle: 'Usuarios, roles y permisos, registro de auditoría', lastLogin: 'Último inicio de sesión', create: 'Crear usuario' },
};

for (const locale of ['de', 'es'] as const) {
  test(`API keys page in ${locale}`, async ({ page }) => {
    await openIn(page, locale, '/api-keys');
    const main = page.locator('main');
    const s = apiKeys[locale];
    await expect(main.getByRole('heading', { level: 1, name: s.title })).toBeVisible();
    await expect(main.getByText(s.subtitle)).toBeVisible();
    await expect(main.getByRole('button', { name: s.create })).toBeVisible();
    await expect(main.getByText('Manage API access tokens')).toHaveCount(0);
    await expect(main.getByRole('button', { name: 'Create Key' })).toHaveCount(0);
  });

  test(`users list in ${locale}`, async ({ page }) => {
    await openIn(page, locale, '/users', 'ymd');
    const main = page.locator('main');
    const s = users[locale];
    await expect(main.getByRole('heading', { level: 1, name: s.title })).toBeVisible();
    await expect(main.getByText(s.subtitle)).toBeVisible();
    await expect(main.getByRole('columnheader', { name: s.lastLogin })).toBeVisible();
    await expect(main.getByRole('button', { name: s.create })).toBeVisible();
    await expect(main.getByText('Access Management')).toHaveCount(0);
    await expect(main.getByRole('columnheader', { name: 'Last Login' })).toHaveCount(0);
    await expect(main.getByRole('button', { name: 'Create User' })).toHaveCount(0);
    // the signed-in user has a last login; it follows the chosen date order (year-month-day)
    await expect(main.locator('tbody tr td:nth-child(5)').filter({ hasText: /^\d{4}-\d{2}-\d{2}/ }).first()).toBeVisible();
  });
}
