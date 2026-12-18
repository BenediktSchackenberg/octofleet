/**
 * The message key for a count: `${key}One` for exactly one, `key` for every other number. English, German and
 * Spanish have these two forms; a locale file has both keys for every count it says in words ("1 device",
 * "2 devices" - never "1 devices" or "device(s)"). scripts/check-i18n.mjs checks that both forms exist.
 */
export const countKey = (key: string, n: number): string => (n === 1 ? `${key}One` : key);
