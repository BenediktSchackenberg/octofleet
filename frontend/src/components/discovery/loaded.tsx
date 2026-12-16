"use client";

import type { ReactNode } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { StateText } from "@/components/ui/facts";

/**
 * A list the page loads from the API: `data` is null until the first answer arrives (loading) or when the load
 * failed (`error`). A page never shows an empty state for a list that has not loaded: "No accounts yet" before the
 * accounts arrived, or after the request failed, would say something that is not true.
 */
export type Loaded<T> = { data: T | null; error: string | null };
export const LOADING: Loaded<never> = { data: null, error: null };

/** GET one endpoint without a toast (the list shows its own error) and pick the part the page needs. */
export async function load<R, T>(endpoint: string, pick: (answer: R) => T): Promise<Loaded<T>> {
  const result = await apiClient.richGet<R>(endpoint, { showErrorToast: false });
  if (!result.ok || !result.data) return { data: null, error: result.error ?? "" };
  return { data: pick(result.data), error: null };
}

/**
 * Loading -> the loading line; failed -> the error (red, with what failed); loaded and empty -> the empty state;
 * loaded with entries -> the list. `testId` marks the line shown instead of the list, so a test can wait for it.
 */
export function LoadedList<T>({ list, empty, testId, children }: {
  list: Loaded<T[]>; empty: ReactNode; testId?: string; children: (items: T[]) => ReactNode;
}) {
  const { t } = useI18n();
  if (list.error !== null) {
    return <p role="alert" className="text-sm" data-testid={testId ? `${testId}-error` : undefined}>
      <StateText tone="bad">{t("discovery.loadFailed", { error: list.error })}</StateText></p>;
  }
  if (list.data === null) {
    return <p className="text-sm text-muted-foreground" data-testid={testId ? `${testId}-loading` : undefined}>
      {t("common.loading")}</p>;
  }
  if (list.data.length === 0) {
    return <p className="text-sm text-muted-foreground" data-testid={testId ? `${testId}-empty` : undefined}>{empty}</p>;
  }
  return <>{children(list.data)}</>;
}
