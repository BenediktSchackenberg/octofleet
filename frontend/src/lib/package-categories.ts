/** The categories offered in the package forms (keys of packagesPage.categoryNames in the locales). */
export const PACKAGE_CATEGORIES = ["browser", "runtime", "utility", "security", "office", "communication", "development", "media"] as const;

/** A category name in the user's language; a category the catalog does not know is shown as stored. */
export function categoryLabel(t: (key: string) => string, category: string): string {
  const key = category.toLowerCase();
  return (PACKAGE_CATEGORIES as readonly string[]).includes(key) ? t(`packagesPage.categoryNames.${key}`) : category;
}
