/**
 * Light, dark or the system's choice. The choice is stored in localStorage (`octofleet-theme`);
 * `THEME_INIT_SCRIPT` runs in <head> before the first paint, so a page never flashes in the
 * wrong theme. The resolved theme is a `light` or `dark` class on <html> plus `color-scheme`.
 */
import { useSyncExternalStore } from "react";

import { THEME_KEY, LEGACY_THEME_KEY, DARK_QUERY, type ThemePref, type ResolvedTheme } from "./theme-init";

export { THEME_KEY, THEME_PREFS, THEME_INIT_SCRIPT, type ThemePref, type ResolvedTheme } from "./theme-init";

function isPref(v: unknown): v is ThemePref {
  return v === "light" || v === "dark" || v === "system";
}

export function readThemePref(): ThemePref {
  try {
    const v = localStorage.getItem(THEME_KEY) ?? localStorage.getItem(LEGACY_THEME_KEY);
    return isPref(v) ? v : "system";
  } catch {
    return "system";
  }
}

export function systemTheme(): ResolvedTheme {
  try {
    return window.matchMedia(DARK_QUERY).matches ? "dark" : "light";
  } catch {
    return "dark";
  }
}

export function resolveTheme(pref: ThemePref): ResolvedTheme {
  return pref === "system" ? systemTheme() : pref;
}

const listeners = new Set<() => void>();

function apply(pref: ThemePref) {
  const root = document.documentElement;
  const resolved = resolveTheme(pref);
  root.classList.remove("light", "dark");
  root.classList.add(resolved);
  root.style.colorScheme = resolved;
  root.setAttribute("data-theme-pref", pref);
  listeners.forEach((l) => l());
}

export function setThemePref(pref: ThemePref) {
  try {
    localStorage.setItem(THEME_KEY, pref);
    localStorage.removeItem(LEGACY_THEME_KEY);
  } catch {
    /* private mode: the choice lasts for this page only */
  }
  apply(pref);
}

let watching = false;
function subscribe(listener: () => void) {
  listeners.add(listener);
  if (!watching && typeof window !== "undefined") {
    watching = true;
    // "system" follows the OS while the page is open; another tab's choice is taken over
    window.matchMedia?.(DARK_QUERY).addEventListener?.("change", () => {
      if (readThemePref() === "system") apply("system");
    });
    window.addEventListener("storage", (e) => {
      if (e.key === THEME_KEY) apply(readThemePref());
    });
  }
  return () => listeners.delete(listener);
}

function snapshot(): string {
  const root = document.documentElement;
  return `${root.getAttribute("data-theme-pref") ?? readThemePref()}:${root.classList.contains("light") ? "light" : "dark"}`;
}

/** The stored choice and the theme in effect; re-renders when either changes. */
export function useTheme(): { pref: ThemePref; resolved: ResolvedTheme; setPref: (p: ThemePref) => void } {
  const snap = useSyncExternalStore(subscribe, snapshot, () => "system:dark");
  const [pref, resolved] = snap.split(":") as [ThemePref, ResolvedTheme];
  return { pref, resolved, setPref: setThemePref };
}
