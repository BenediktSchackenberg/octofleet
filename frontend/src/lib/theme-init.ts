/**
 * Theme constants and the <head> script, without React: the root layout (a server component)
 * imports this file. See lib/theme.ts.
 */
export type ThemePref = "light" | "dark" | "system";
export type ResolvedTheme = "light" | "dark";

export const THEME_PREFS: ThemePref[] = ["light", "dark", "system"];
export const THEME_KEY = "octofleet-theme";
/** Older builds stored the header toggle's choice here. */
export const LEGACY_THEME_KEY = "theme";
export const DARK_QUERY = "(prefers-color-scheme: dark)";

/** Kept in one line of plain ES5: it is inlined into <head> and must not throw. */
export const THEME_INIT_SCRIPT =
  "(function(){var d=document.documentElement,p='system';try{p=localStorage.getItem('" + THEME_KEY + "')||localStorage.getItem('" + LEGACY_THEME_KEY + "')||'system'}catch(e){}" +
  "if(p!=='light'&&p!=='dark')p='system';var r=p;if(p==='system'){try{r=window.matchMedia('" + DARK_QUERY + "').matches?'dark':'light'}catch(e){r='dark'}}" +
  "d.classList.remove('light','dark');d.classList.add(r);d.style.colorScheme=r;d.setAttribute('data-theme-pref',p)})();";
