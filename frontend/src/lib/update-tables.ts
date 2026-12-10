/**
 * The update tables of a node (available, installed, history; Linux packages) share their column
 * widths (table-fixed), so the columns line up from one table to the next.
 */
export const UPDATE_COLS = {
  select: "w-10",
  kb: "w-32",
  type: "w-40",
  date: "w-36",
  status: "w-36",
  version: "w-64",
  source: "w-48",
} as const;

/** Type of a Windows update from its title (history) or the hotfix description */
export function installedUpdateType(title: string | undefined, description?: string | undefined): string {
  const text = title ?? "";
  if (/\.NET/i.test(text)) return "dotnet";
  if (/Cumulative Update/i.test(text)) return "cumulative";
  if (/Servicing Stack/i.test(text)) return "servicingStack";
  if (/Security Update/i.test(text) || /Security Update/i.test(description ?? "")) return "security";
  return "update";
}

/** The key the agent lists an update without a KB by ("UPDATE-" and the first 8 characters of its
 *  Windows Update ID: drivers, Store apps, some Defender platform updates). Not a KB: the KB column
 *  shows "-" for it, texts name such an update by its title. */
export function isKblessKey(key: string | null | undefined): boolean {
  return !!key && /^UPDATE-/i.test(key);
}

/** How a text names an update: its KB, or for a KB-less one its title when known (else the key) */
export function updateName(key: string, titles?: Record<string, string | null | undefined>): string {
  return isKblessKey(key) ? (titles?.[key] || key) : key;
}

/** Type of an available update: the agent's classification first (driver, feature update - by
 *  Microsoft's classification IDs, the same on every Windows language), else from the title */
export function availableUpdateType(update: { category?: string | null; title?: string }): string {
  if (update.category === "driver") return "driver";
  if (update.category === "feature") return "feature";
  return installedUpdateType(update.title);
}

/** Type of a Windows Update history entry. The history has no classification for most entries
 *  (drivers come with no category at all): the server's catalog category first (an entry that was
 *  listed as available before), else a driver by its title - Windows Update names drivers
 *  "<vendor> - <class> - <date/version>" or "... Driver Update (<version>)", in English on every Windows
 *  language - only for entries without a KB; else as an installed update. */
export function historyUpdateType(entry: { category?: string | null; title?: string; kbId?: string | null; kb?: string | null }): string {
  if (entry.category === "driver") return "driver";
  if (entry.category === "feature") return "feature";
  const title = entry.title ?? "";
  if (!(entry.kbId || entry.kb) && (/\bDriver Update\b/i.test(title) || /^[^-]+ - [^-]+ - .*\d+\.\d+/.test(title))) return "driver";
  const type = installedUpdateType(title);
  // a title without "Security Update" (the Malicious Software Removal Tool) of a security update: its category says so
  return type === "update" && entry.category === "security" ? "security" : type;
}

/** The Microsoft Update Catalog's search for a KB, for hotfixes nobody has a title for. The catalog finds
 *  every KB Windows Update ships (servicing stack updates and enablement packages too); the
 *  support.microsoft.com/help/<number> pages exist only for KBs with an article. */
export function kbCatalogUrl(kb: string): string | null {
  const id = /^KB\d+$/i.exec(kb.trim())?.[0];
  return id ? `https://www.catalog.update.microsoft.com/Search.aspx?q=${id.toUpperCase()}` : null;
}

/** Type of an installed KB: the kind of its servicing package the agent read (servicing stack, enablement
 *  package, cumulative update, .NET rollup), else from its title or the hotfix description */
export function hotfixUpdateType(kind: string | null | undefined, title: string | undefined, description?: string | undefined): string {
  if (kind === "servicingStack" || kind === "enablement" || kind === "cumulative" || kind === "dotnet") return kind;
  return installedUpdateType(title, description);
}

export type RebootBehavior = "never" | "always" | "can" | "unknown";

/* Linux packages: the reboot estimate comes from the server (reboot_behavior per update, linux_reboot_behavior
   in backend/routers/patches.py), the same for the node page, the install dialog and the fleet view. */

/** The newest installation entry of a KB in the Windows Update history: a failed attempt followed by a
 *  successful one (e.g. a cumulative update installed again after its servicing stack) shows the success */
export function latestInstallEntry<T extends { kbId?: string; kb?: string; operation?: string; installedDate?: string; installedOn?: string }>(
  history: T[] | undefined, kb: string): T | undefined {
  const time = (u: T) => Date.parse(u.installedDate || u.installedOn || "") || 0;
  return (history ?? [])
    .filter((u) => (u.kbId || u.kb) === kb && (u.operation ?? "Installation") === "Installation")
    .reduce<T | undefined>((newest, u) => (!newest || time(u) > time(newest) ? u : newest), undefined);
}

/** Badge variant of an update result: successful stays quiet, failed stands out */
export function resultVariant(ok: boolean | undefined): "outline" | "destructive" {
  return ok === false ? "destructive" : "outline";
}

/** History entries without a KB that repeat with the same title, day and result (Store app updates such as
 *  "...Microsoft.WindowsAppRuntime.2", several a day) as one entry with a count; the order is kept and
 *  entries with a KB are never grouped */
export function groupHistory<T extends { kbId?: string | null; kb?: string | null; title?: string | null;
  installedOn?: string | null; installedDate?: string | null; resultCode?: string | null }>(history: T[]): { entry: T; count: number }[] {
  const groups: { entry: T; count: number }[] = [];
  const byKey = new Map<string, { entry: T; count: number }>();
  for (const entry of history) {
    if (entry.kbId || entry.kb || !entry.title) {
      groups.push({ entry, count: 1 });
      continue;
    }
    const day = (entry.installedOn ?? entry.installedDate ?? "").slice(0, 10);
    const key = JSON.stringify([entry.title, day, entry.resultCode ?? ""]);
    const group = byKey.get(key);
    if (group) {
      group.count += 1;
    } else {
      const created = { entry, count: 1 };
      byKey.set(key, created);
      groups.push(created);
    }
  }
  return groups;
}
