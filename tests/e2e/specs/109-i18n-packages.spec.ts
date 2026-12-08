import { test, expect, Page } from '@playwright/test';

// The package catalog and the software repository follow the selected language (#188): headings,
// filters, column headers and buttons were hard-coded (the catalog in German, the repository in English).
async function open(page: Page, locale: string, path: string) {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate((l) => localStorage.setItem('locale', l), locale);
  await page.goto(path, { waitUntil: 'domcontentloaded' });
}

const PACKAGES = {
  de: { title: 'Pakete', description: 'Software-Katalog für die Verteilung', categories: 'Kategorien', newPackage: /Neues Paket/, search: /Pakete suchen/ },
  es: { title: 'Paquetes', description: 'Catálogo de software para el despliegue', categories: 'Categorías', newPackage: /Nuevo paquete/, search: /Buscar paquetes/ },
};

const REPO = {
  de: { title: /Software-Repository/, headers: [/^Datei$/i, /^Typ$/i, /^Größe$/i], upload: /Hochladen/, search: /Dateien suchen/ },
  es: { title: /Repositorio de software/, headers: [/^Archivo$/i, /^Tipo$/i, /^Tamaño$/i], upload: /Subir/, search: /Buscar archivos/ },
};

for (const locale of ['de', 'es'] as const) {
  test(`packages page in ${locale}`, async ({ page }) => {
    const s = PACKAGES[locale];
    await open(page, locale, '/packages');
    await expect(page.getByRole('heading', { level: 1, name: s.title, exact: true })).toBeVisible();
    await expect(page.getByText(s.description, { exact: true })).toBeVisible();
    await expect(page.getByLabel(s.categories)).toBeVisible();  // the category filter in the filter row
    await expect(page.getByRole('button', { name: s.newPackage }).first()).toBeVisible();
    await expect(page.getByPlaceholder(s.search)).toBeVisible();
    // the English originals are gone
    await expect(page.getByRole('heading', { level: 1, name: 'Packages', exact: true })).toHaveCount(0);
    await expect(page.getByRole('button', { name: /New package/ })).toHaveCount(0);
  });

  test(`repository page in ${locale}`, async ({ page }) => {
    const s = REPO[locale];
    await open(page, locale, '/repo');
    await expect(page.getByRole('heading', { level: 1, name: s.title })).toBeVisible();
    for (const header of s.headers) await expect(page.getByRole('columnheader', { name: header })).toBeVisible();
    await expect(page.getByRole('button', { name: s.upload }).first()).toBeVisible();
    await expect(page.getByPlaceholder(s.search)).toBeVisible();
    // the English originals are gone
    await expect(page.getByRole('heading', { level: 1, name: /Software Repository/ })).toHaveCount(0);
    await expect(page.getByRole('columnheader', { name: /^(File|Size)$/i })).toHaveCount(0);
    await expect(page.getByRole('button', { name: /^⬆️ Upload$/ })).toHaveCount(0);
    await expect(page.getByPlaceholder(/Search files/)).toHaveCount(0);
  });
}
