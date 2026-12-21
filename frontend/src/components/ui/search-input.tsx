"use client";
import * as React from "react";
import { Search } from "lucide-react";
import { ClearButton } from "@/components/ui/clear-button";
import { useI18n } from "@/lib/i18n-context";
import { cn } from "@/lib/utils";

/**
 * The search field of a list (docs/UI-STYLE.md, "Search fields"): a magnifier on the left and, once
 * something is typed, an x on the right that empties it (Escape does the same). The browser's own
 * clear button of type="search" is hidden: Chromium shows it barely visible in dark mode, Firefox not at all.
 * Controlled: the page owns the value (and keeps it in the URL where the list is filtered there).
 */
export function SearchInput({ value, onChange, label, placeholder, className, testId, autoFocus, onKeyDown, onFocus, onBlur }: {
  value: string;
  onChange: (value: string) => void;
  /** The field's accessible name (also the placeholder unless one is given) */
  label: string;
  placeholder?: string;
  /** Classes of the wrapper: width and margins (default: full width up to max-w-md) */
  className?: string;
  /** data-testid of the input; the x gets `${testId}-clear` */
  testId?: string;
  autoFocus?: boolean;
  onKeyDown?: (e: React.KeyboardEvent<HTMLInputElement>) => void;
  /** with useUrlText (a search kept in the URL): the URL is not read back into the field while it has the focus */
  onFocus?: () => void;
  onBlur?: () => void;
}) {
  const { t } = useI18n();
  const ref = React.useRef<HTMLInputElement>(null);
  const clear = () => { onChange(""); ref.current?.focus(); };
  return (
    <div className={cn("relative w-full max-w-md", className)}>
      <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
      <input ref={ref} type="search" value={value} onChange={(e) => onChange(e.target.value)} aria-label={label}
        placeholder={placeholder ?? label} data-testid={testId} autoFocus={autoFocus} onFocus={onFocus} onBlur={onBlur}
        onKeyDown={(e) => {
          if (e.key === "Escape" && value) { e.preventDefault(); clear(); }
          onKeyDown?.(e);
        }}
        className="h-9 w-full rounded-md border border-input bg-background pl-8 pr-9 text-sm placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring [&::-webkit-search-cancel-button]:appearance-none" />
      {value && <ClearButton label={t("common.clearSearch")} testId={testId ? `${testId}-clear` : "search-clear"} onClick={clear} />}
    </div>
  );
}
