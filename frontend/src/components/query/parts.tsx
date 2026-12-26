"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Clock, Loader2, type LucideIcon } from "lucide-react";
import { BusyButton } from "@/components/ui/busy-button";
import { INLINE_ICON } from "@/components/ui/inline-icon";
import { SearchSelect } from "@/components/search-select";
import { useI18n } from "@/lib/i18n-context";
import { formatNumber } from "@/lib/format";
import { queryApi, type QueryDSL, type QueryResult, type RunStatus } from "@/lib/query-api";
import { useAnswer } from "./use-answer";

const STATUS: Record<RunStatus, [LucideIcon, string]> = {
  success: [CheckCircle2, "text-green-600 dark:text-green-400"],
  error: [AlertCircle, "text-red-600 dark:text-red-400"],
  timeout: [Clock, "text-amber-600 dark:text-amber-400"],
  cancelled: [AlertCircle, "text-muted-foreground"],
};

export function RunState({ status }: { status: RunStatus | null }) {
  const { t } = useI18n();
  if (!status) return <span className="text-muted-foreground">-</span>;
  const [Icon, color] = STATUS[status] ?? STATUS.cancelled;
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap ${color}`}>
      <Icon className={INLINE_ICON} aria-hidden="true" />{t(`queryPage.status.${status}`)}
    </span>
  );
}

export function useMs() {
  const { t } = useI18n();
  return (ms: number | null) => (ms === null ? "-" : t("queryPage.ms", { ms: formatNumber(ms, { maximumFractionDigits: 1 }) }));
}

/** What a query asks for, in one line */
export function QueryLine({ query }: { query: QueryDSL }) {
  const { t } = useI18n();
  const text = [
    `FROM ${query.from || "-"}`, // i18n-ignore: SQL keyword
    ...(query.joins ?? []).map((j) => `JOIN ${j.table}`), // i18n-ignore: SQL keyword
    ...(query.where?.length ? [`WHERE ${query.where.map((w) => `${w.field} ${w.op}${w.value === undefined ? "" : ` ${String(w.value)}`}`).join(", ")}`] : []), // i18n-ignore: SQL keyword
    ...(query.select?.length ? [`SELECT ${t("queryPage.cols", { count: query.select.length })}`] : []), // i18n-ignore: SQL keyword
  ].join(" ");
  return <code className="block truncate font-mono text-xs" title={text}>{text}</code>;
}

/** A list that did not load: why, and a way to try again */
export function LoadError({ error, onRetry }: { error: string; onRetry: () => Promise<unknown> }) {
  const { t } = useI18n();
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 py-2 text-sm text-red-600 dark:text-red-400">
      <span>{t("queryPage.loadFailed", { reason: error })}</span>
      <BusyButton size="sm" variant="outline" onAction={onRetry}>{t("widgets.retry")}</BusyButton>
    </div>
  );
}

export function LoadingLine() {
  const { t } = useI18n();
  return (
    <p className="flex items-center gap-2 py-2 text-sm text-muted-foreground">
      <Loader2 className="size-4 animate-spin" aria-hidden="true" />{t("common.loading")}
    </p>
  );
}

export const cellText = (value: unknown): string =>
  value === null || value === undefined ? "-" : typeof value === "object" ? JSON.stringify(value) : String(value);

/** The rows of a result as a small table */
export function ResultTable({ result, rows = result.rows.length, className = "" }: { result: QueryResult; rows?: number; className?: string }) {
  return (
    <div className={`overflow-auto ${className}`}>
      <table className="w-full text-xs">
        <thead className="sticky top-0 bg-muted">
          <tr>{result.columns.map((c) => <th key={c} className="px-2 py-1.5 text-left font-medium text-muted-foreground">{c}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-border">
          {result.rows.slice(0, rows).map((r, i) => (
            <tr key={i}>
              {result.columns.map((c) => (
                <td key={c} className="max-w-[240px] truncate px-2 py-1 font-mono" title={cellText(r[c])}>{cellText(r[c])}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const PICK_LIMIT = 20;
const PICK_PAUSE_MS = 250;

/** The choice of a saved query, searched on the server */
export function SavedQueryPick({ value, onChange }: { value: string | null; onChange: (id: string | null, name: string) => void }) {
  const { t } = useI18n();
  const [typed, setTyped] = useState("");
  const [q, setQ] = useState("");
  const [chosen, setChosen] = useState<{ id: string; label: string } | null>(null);
  useEffect(() => {
    const timer = setTimeout(() => setQ(typed.trim()), PICK_PAUSE_MS);
    return () => clearTimeout(timer);
  }, [typed]);
  const { data, error, loading } = useAnswer(useCallback(() => queryApi.saved({ q, limit: PICK_LIMIT }), [q]));
  const found = (data?.items ?? []).map((s) => ({ id: s.id, label: s.name, hint: s.category ?? undefined }));
  const options = chosen && !found.some((o) => o.id === chosen.id) ? [chosen, ...found] : found;
  return (
    <SearchSelect options={options} value={value} label={t("queryPage.savedQuery")} placeholder={t("queryPage.chooseSaved")}
      onQuery={setTyped} more={data ? Math.max(0, data.total - data.items.length) : undefined}
      emptyText={error ?? (loading ? t("common.loading") : undefined)}
      onChange={(id) => {
        const option = options.find((o) => o.id === id) ?? null;
        setChosen(option);
        setTyped("");
        onChange(id, option?.label ?? "");
      }} />
  );
}
