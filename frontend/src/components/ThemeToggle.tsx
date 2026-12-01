"use client";

import { useI18n } from "@/lib/i18n-context";
import { THEME_PREFS, useTheme, type ThemePref } from "@/lib/theme";
import { Monitor, Moon, Sun, type LucideIcon } from "lucide-react";
import { Toaster } from "sonner";

const ICONS: Record<ThemePref, LucideIcon> = { light: Sun, dark: Moon, system: Monitor };

/** Header menu: light, dark or the system's choice (opens on hover and on keyboard focus). */
export function ThemeToggle() {
  const { pref, setPref } = useTheme();
  const { t } = useI18n();
  const Icon = ICONS[pref];

  return (
    <div className="relative group" data-testid="theme-menu">
      <button
        type="button"
        className="p-2 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
        title={t("theme.menuTitle")}
        aria-label={t("theme.menuTitle")}
        aria-haspopup="menu"
      >
        <Icon className="h-4 w-4" />
      </button>
      <div
        role="menu"
        className="absolute right-0 top-full mt-1 min-w-40 py-1 rounded-lg border bg-popover text-popover-foreground shadow-lg z-50 opacity-0 invisible group-hover:opacity-100 group-hover:visible group-focus-within:opacity-100 group-focus-within:visible transition-all"
      >
        <div className="px-4 pt-2 pb-1 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
          {t("theme.heading")}
        </div>
        {THEME_PREFS.map((p) => {
          const ItemIcon = ICONS[p];
          return (
            <button
              key={p}
              type="button"
              role="menuitemradio"
              aria-checked={pref === p}
              data-theme-option={p}
              onClick={() => setPref(p)}
              className={`w-full flex items-center gap-2 px-4 py-1.5 text-left text-sm hover:bg-muted ${
                pref === p ? "text-primary" : "text-foreground"
              }`}
            >
              <ItemIcon className="h-4 w-4" />
              {t(`theme.${p}`)}
            </button>
          );
        })}
      </div>
    </div>
  );
}

/** Light, dark, system as one row of buttons (Settings page). */
export function ThemeChoice() {
  const { pref, setPref } = useTheme();
  const { t } = useI18n();
  return (
    <div role="radiogroup" aria-label={t("theme.heading")} className="inline-flex rounded-md border p-0.5">
      {THEME_PREFS.map((p) => {
        const ItemIcon = ICONS[p];
        return (
          <button
            key={p}
            type="button"
            role="radio"
            aria-checked={pref === p}
            onClick={() => setPref(p)}
            className={`flex items-center gap-1.5 rounded px-3 py-1 text-sm transition-colors ${
              pref === p ? "bg-muted text-foreground" : "text-muted-foreground hover:text-foreground"
            }`}
          >
            <ItemIcon className="h-4 w-4" />
            {t(`theme.${p}`)}
          </button>
        );
      })}
    </div>
  );
}

/** Toasts in the theme in effect. */
export function ThemedToaster() {
  const { resolved } = useTheme();
  return <Toaster position="top-right" richColors closeButton theme={resolved} />;
}
