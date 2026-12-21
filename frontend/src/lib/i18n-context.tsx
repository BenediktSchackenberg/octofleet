"use client";

import React, { createContext, useContext, useState, useEffect, useCallback, ReactNode } from "react";
import de from "@/locales/de.json";
import en from "@/locales/en.json";
import es from "@/locales/es.json";
import { DATE_ORDERS, TIME_FORMATS, setFormatLocale, setFormatPreferences, type DateOrder, type TimeFormat } from "@/lib/format";

type Locale = "de" | "en" | "es";
type Translations = typeof de;

interface I18nContextType {
  locale: Locale;
  setLocale: (locale: Locale) => void;
  timeFormat: TimeFormat;
  setTimeFormat: (format: TimeFormat) => void;
  dateOrder: DateOrder;
  setDateOrder: (order: DateOrder) => void;
  t: (key: string, params?: Record<string, string | number>) => string;
}

const translations: Record<Locale, Translations> = { de, en, es };

const I18nContext = createContext<I18nContextType | undefined>(undefined);

// The provider's t, for code outside components (e.g. the API client's error toasts).
let activeTranslate: (key: string, params?: Record<string, string | number>) => string = (key) => key;

/** Translate outside React components; follows the language selected in the UI. */
export function translate(key: string, params?: Record<string, string | number>): string {
  return activeTranslate(key, params);
}

function getNestedValue(obj: any, path: string): unknown {
  return path.split(".").reduce((acc, part) => acc?.[part], obj);
}

/** A text by its key: a string, or a plural text ({one, other}) by params.count - "1 update", "2 updates" */
function pickText(value: unknown, params?: Record<string, string | number>): string | undefined {
  if (typeof value === "string") return value;
  if (value && typeof value === "object" && "other" in value) {
    const forms = value as { one?: string; other: string };
    return params?.count === 1 && typeof forms.one === "string" ? forms.one : forms.other;
  }
  return undefined;
}

export function I18nProvider({ children }: { children: ReactNode }) {
  const [locale, setLocaleState] = useState<Locale>("de");
  const [timeFormat, setTimeFormatState] = useState<TimeFormat>("auto");
  const [dateOrder, setDateOrderState] = useState<DateOrder>("auto");

  useEffect(() => {
    // Load saved locale from localStorage
    const saved = localStorage.getItem("locale") as Locale;
    if (saved && translations[saved]) {
      setLocaleState(saved);
    } else {
      // Auto-detect from browser
      const browserLang = navigator.language.split("-")[0];
      if (browserLang === "de" || browserLang === "en" || browserLang === "es") {
        setLocaleState(browserLang as Locale);
      }
    }
    // Time format and date order, chosen in the language menu
    try {
      const savedTime = localStorage.getItem("timeFormat") as TimeFormat;
      if (TIME_FORMATS.includes(savedTime)) setTimeFormatState(savedTime);
      const savedOrder = localStorage.getItem("dateOrder") as DateOrder;
      if (DATE_ORDERS.includes(savedOrder)) setDateOrderState(savedOrder);
    } catch {
      // storage unavailable: keep the language's defaults
    }
  }, []);

  const setTimeFormat = useCallback((format: TimeFormat) => {
    setTimeFormatState(format);
    try { localStorage.setItem("timeFormat", format); } catch { /* not persisted */ }
  }, []);

  const setDateOrder = useCallback((order: DateOrder) => {
    setDateOrderState(order);
    try { localStorage.setItem("dateOrder", order); } catch { /* not persisted */ }
  }, []);

  const setLocale = useCallback((newLocale: Locale) => {
    setLocaleState(newLocale);
    localStorage.setItem("locale", newLocale);
  }, []);

  const t = useCallback(
    (key: string, params?: Record<string, string | number>): string => {
      let text = pickText(getNestedValue(translations[locale], key), params);
      
      // Fallback to English if not found
      if (!text && locale !== "en") {
        text = pickText(getNestedValue(translations.en, key), params);
      }
      
      // Return key if not found
      if (!text) return key;

      // Replace params like {name} with values
      if (params) {
        Object.entries(params).forEach(([k, v]) => {
          text = text!.replace(new RegExp(`\\{${k}\\}`, "g"), String(v));
        });
      }

      return text;
    },
    [locale]
  );

  // <html lang> says the language the page is in (screen readers, the browser's hyphenation and translation offer):
  // the server renders "de", so it follows every change of the language, also the one read at start
  useEffect(() => {
    document.documentElement.lang = locale;
  }, [locale]);

  // Dates and numbers formatted outside components follow the selected language too.
  setFormatLocale(locale);
  setFormatPreferences(timeFormat, dateOrder);
  activeTranslate = t;

  return (
    <I18nContext.Provider value={{ locale, setLocale, timeFormat, setTimeFormat, dateOrder, setDateOrder, t }}>
      {children}
    </I18nContext.Provider>
  );
}

export function useI18n() {
  const context = useContext(I18nContext);
  if (!context) {
    throw new Error("useI18n must be used within I18nProvider");
  }
  return context;
}

// Language names for display
export const LANGUAGES: Record<Locale, string> = {
  de: "Deutsch",
  en: "English",
  es: "Español",
};
