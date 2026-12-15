/**
 * Values agents report when the hardware does not provide one (WMI on virtual machines, empty
 * SMBIOS fields): "None", "Unknown", "Unspecified", "To be filled by O.E.M.", 0. Shown as if they
 * were data they mislead ("Socket: None", "0 MHz"), so the views treat them as missing.
 */
const PLACEHOLDERS = new Set(["", "none", "unknown", "unspecified", "not specified", "to be filled by o.e.m.", "n/a", "default string"]);

export function hwText(value: unknown): string | null {
  if (value === null || value === undefined) return null;
  const text = String(value).trim();
  return PLACEHOLDERS.has(text.toLowerCase()) ? null : text;
}

/** A positive number, or null for missing values and the 0 placeholders. */
export function hwNumber(value: unknown, min = 0): number | null {
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n) && n > min ? n : null;
}

/** Longest slot name shown after "Slot" before the label column would cut it off */
const SLOT_NAME_MAX = 13;

/**
 * Short, distinct names for a machine's memory slots (the label is "Slot <name>"), with the full locator
 * (and bank) as hover text. The locator (else the bank label) as it is when it is short. Long locators
 * that share a prefix lose it at a word boundary: a laptop's "Bottom-OnBoard 1" ... "Bottom-OnBoard 8"
 * become "1" ... "8". When that still does not give short, distinct names, the slots are numbered in the
 * reported order - never several labels that the column cuts off to the same text. A single slot without
 * any name has none (the label is just "Slot").
 */
export function memorySlotNames(modules: { deviceLocator?: unknown; bankLabel?: unknown }[]): { name: string | null; full: string | null }[] {
  const full = modules.map((mod) => {
    const locator = hwText(mod.deviceLocator);
    const bank = hwText(mod.bankLabel);
    return [locator ?? bank, locator && bank !== locator ? bank : null].filter(Boolean).join(" · ") || null; // i18n-ignore
  });
  const names = modules.map((mod) => hwText(mod.deviceLocator) ?? hwText(mod.bankLabel));
  const usable = (list: (string | null)[]) => {
    const named = list.filter((n): n is string => n !== null);
    return named.every((n) => n.length <= SLOT_NAME_MAX) && new Set(named).size === named.length
      && list.length - named.length <= (list.length === 1 ? 1 : 0);
  };
  let chosen: (string | null)[] | null = usable(names) ? names : null;
  if (!chosen && names.length > 1 && names.every((n) => n !== null)) {
    // the common prefix, cut back to its last space, dash, underscore or dot
    const all = names as string[];
    let prefix = all[0];
    for (const n of all) while (!n.startsWith(prefix)) prefix = prefix.slice(0, -1);
    const cut = Math.max(...[" ", "-", "_", "."].map((sep) => prefix.lastIndexOf(sep))) + 1;
    const rest = all.map((n) => n.slice(cut).trim() || null);
    if (cut > 0 && usable(rest)) chosen = rest;
  }
  return modules.map((_, i) => {
    const name = chosen ? chosen[i] : String(i + 1);
    // the hover text only when the label does not already say it all
    return { name, full: full[i] === name ? null : full[i] };
  });
}
