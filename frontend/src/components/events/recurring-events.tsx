"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowDown, Loader2, ShieldAlert, X } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime, formatNumber } from "@/lib/format";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import {
  DEFAULT_RECURRING, listHref, recurringApiQuery, recurringFromParams, recurringToParams, RECURRING_RANGES, RECURRING_SOURCES,
  type RecurringFilters, type RecurringGroup, type RecurringResult, type RecurringSort, type RecurringSource,
} from "@/lib/event-recurring";

const HEAD = "h-8 text-xs font-medium uppercase tracking-wide text-muted-foreground";
const CELL = "px-2 py-1.5 align-top";
const SEVERITY_CLASS: Record<string, string> = {
  critical: "text-red-400 font-medium", high: "text-red-400", medium: "text-amber-400", low: "text-sky-400", info: "text-muted-foreground",
};

/**
 * The Events page's Recurring view: the events of a time range grouped by source, log or type,
 * provider and event ID, with the number of events and nodes, first and last seen and the nodes
 * with the most of them; sorted by nodes or events. A group opens the list with its events.
 * Filters in the URL (`view=recurring`, see lib/event-recurring.ts).
 */
export function RecurringEvents() {
  const { t } = useI18n();
  const router = useRouter();
  // The view renders on the client only (the page reads useSearchParams under Suspense), so the
  // filters come from the URL at once
  const [filters, setFilters] = useState<RecurringFilters>(() =>
    typeof window === "undefined" ? DEFAULT_RECURRING : recurringFromParams(new URLSearchParams(window.location.search)));
  // the answer with the question it belongs to: another question shows "counting" until its own arrives
  const [answer, setAnswer] = useState<{ key: string; result?: RecurringResult; error?: string } | null>(null);
  const [cancelledKey, setCancelledKey] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const key = recurringApiQuery(filters).toString();

  useEffect(() => {
    const read = () => setFilters(recurringFromParams(new URLSearchParams(window.location.search)));
    window.addEventListener("popstate", read);
    return () => window.removeEventListener("popstate", read);
  }, []);

  const update = (patch: Partial<RecurringFilters>) => {
    const next = { ...filters, ...patch };
    setFilters(next);
    // replaceState with null (not history.state), so the page's useSearchParams stays in step
    window.history.replaceState(null, "", `${window.location.pathname}?${recurringToParams(next)}`);
  };

  useEffect(() => {
    const controller = new AbortController();
    abortRef.current = controller;
    apiClient.richGet<RecurringResult>(`/events/recurring?${key}`, { signal: controller.signal, showErrorToast: false })
      .then(res => {
        if (controller.signal.aborted) return;
        setAnswer(res.ok && res.data ? { key, result: res.data } : { key, error: res.error || t("eventsRecurring.loadFailed") });
      });
    return () => controller.abort();
  }, [key, t]);

  const cancelled = cancelledKey === key && answer?.key !== key;
  const loading = answer?.key !== key && !cancelled;
  // the last answer stays on screen while the next is counted
  const result = answer?.result ?? null;
  const error = cancelled ? t("eventsRecurring.cancelled") : answer?.key === key ? answer.error ?? null : null;
  const cancel = () => {
    abortRef.current?.abort();
    setCancelledKey(key);
  };

  const toggleSource = (s: RecurringSource) =>
    update({ sources: filters.sources.includes(s) ? filters.sources.filter(x => x !== s) : [...filters.sources, s] });
  const showSecurity = !filters.sources.length || filters.sources.includes("security");
  const groups = result?.groups ?? [];
  const chip = (on: boolean) =>
    `rounded-md border px-2 py-1 text-xs transition-colors ${on ? "border-foreground/40 bg-muted text-foreground" : "border-border text-muted-foreground hover:text-foreground"}`;

  const sortHead = (key: RecurringSort, label: string) => (
    <TableHead className={`${HEAD} text-right`} aria-sort={filters.sort === key ? "descending" : "none"}>
      <button type="button" onClick={() => update({ sort: key })} data-testid={`recurring-sort-${key}`}
        className={`inline-flex items-center gap-1 uppercase ${filters.sort === key ? "text-foreground" : "hover:text-foreground"}`}>
        {label}{filters.sort === key && <ArrowDown className="h-3 w-3" aria-hidden="true" />}
      </button>
    </TableHead>
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2 border-b pb-4 text-sm" data-testid="recurring-controls">
        <select value={filters.range} onChange={e => update({ range: e.target.value as RecurringFilters["range"] })}
          aria-label={t("eventsPage.range")} data-testid="recurring-range" className="h-9 rounded-lg border bg-background px-3 text-sm">
          {RECURRING_RANGES.map(r => <option key={r} value={r}>{t(`eventsPage.ranges.${r}`)}</option>)}
        </select>
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={t("eventsPage.source")}>
          <span className="mr-1 text-xs uppercase tracking-wide text-muted-foreground">{t("eventsPage.source")}</span>
          {RECURRING_SOURCES.map(s => (
            <button key={s} type="button" aria-pressed={filters.sources.includes(s)} onClick={() => toggleSource(s)}
              className={chip(filters.sources.includes(s))} data-testid={`recurring-source-${s}`}>
              {t(`eventsPage.sources.${s}`)}
            </button>
          ))}
        </div>
        {showSecurity && (
          <label className="flex items-center gap-1.5 text-sm text-muted-foreground" title={t("eventsPage.serviceLogonsHelp")}>
            <input type="checkbox" checked={filters.serviceLogons} onChange={e => update({ serviceLogons: e.target.checked })}
              data-testid="recurring-service-logons" />
            {t("eventsPage.serviceLogons")}
          </label>
        )}
      </div>

      {/* State line: what was counted, loading with cancel, stopped, errors */}
      <div className="flex min-h-6 flex-wrap items-center gap-3 text-sm" aria-live="polite" data-testid="recurring-state">
        {loading ? (
          <>
            <span className="flex items-center gap-2 text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />{t("eventsRecurring.counting")}</span>
            <button type="button" onClick={cancel} className="flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs hover:bg-muted" data-testid="recurring-cancel">
              <X className="h-3.5 w-3.5" aria-hidden="true" />{t("common.cancel")}
            </button>
          </>
        ) : error ? (
          <span className="text-red-400">{error}</span>
        ) : result ? (
          <span className="text-muted-foreground" data-testid="recurring-summary">
            {t("eventsRecurring.summary", {
              shown: formatNumber(groups.length), total: formatNumber(result.total),
              since: formatDateTime(result.since), until: formatDateTime(result.until),
            })}
          </span>
        ) : null}
        {!loading && result?.sources.filter(s => s.countedSince).map(s => (
          <span key={s.source} className="text-muted-foreground" data-testid="recurring-counted-since">
            {t("eventsRecurring.countedSince", { source: t(`eventsPage.sources.${s.source}`), since: formatDateTime(s.countedSince) })}
          </span>
        ))}
        {!loading && result?.stopped && (
          <span className="flex items-center gap-1.5 text-amber-400" data-testid="recurring-stopped">
            <ShieldAlert className="h-4 w-4" aria-hidden="true" />
            {t("eventsRecurring.stopped", { sources: result.stoppedSources.map(s => t(`eventsPage.sources.${s}`)).join(", ") })}
          </span>
        )}
      </div>

      <Table data-testid="recurring-table">
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead className={HEAD}>{t("eventsPage.columns.event")}</TableHead>
            <TableHead className={HEAD}>{t("eventsPage.columns.source")}</TableHead>
            <TableHead className={HEAD}>{t("eventsPage.columns.eventId")}</TableHead>
            {sortHead("nodes", t("eventsRecurring.columns.nodes"))}
            {sortHead("events", t("eventsRecurring.columns.events"))}
            <TableHead className={HEAD}>{t("eventsRecurring.columns.firstSeen")}</TableHead>
            <TableHead className={HEAD}>{t("eventsRecurring.columns.lastSeen")}</TableHead>
            <TableHead className={HEAD}>{t("eventsRecurring.columns.topNodes")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody className="border-b">
          {groups.length === 0 && !loading ? (
            <TableRow className="hover:bg-transparent">
              <TableCell colSpan={8} className="py-3 text-sm text-muted-foreground">{t("eventsRecurring.empty")}</TableCell>
            </TableRow>
          ) : groups.map(g => {
            const href = result ? listHref(g, result) : "/events";
            return (
              <TableRow key={`${g.source}|${g.type}|${g.provider}|${g.eventId}`} data-testid="recurring-row"
                className="cursor-pointer" onClick={() => router.push(href)}>
                <TableCell className={`${CELL} max-w-[28rem]`}>
                  <Link href={href} onClick={ev => ev.stopPropagation()} className="font-medium hover:underline" data-testid="recurring-open"
                    title={t("eventsRecurring.openList")}>
                    {groupLabel(t, g)}
                  </Link>
                  {g.message && <div className="truncate text-xs text-muted-foreground" title={g.message}>{g.message}</div>}
                </TableCell>
                <TableCell className={`${CELL} text-muted-foreground`} data-testid="recurring-source">
                  {sourceLabel(t, g)}
                  {g.severity && g.severity !== "info" && (
                    <span className={`ml-2 ${SEVERITY_CLASS[g.severity] ?? ""}`}>{t(`eventsPage.severities.${g.severity in SEVERITY_CLASS ? g.severity : "info"}`)}</span>
                  )}
                </TableCell>
                <TableCell className={`${CELL} font-mono tabular-nums text-muted-foreground`}>{g.eventId ?? "-"}</TableCell>
                <TableCell className={`${CELL} text-right tabular-nums`} data-testid="recurring-nodes">{formatNumber(g.nodes)}</TableCell>
                <TableCell className={`${CELL} text-right tabular-nums`} data-testid="recurring-events">{formatNumber(g.events)}</TableCell>
                <TableCell className={`${CELL} tabular-nums text-muted-foreground`} title={g.firstSeen}>{formatDateTime(g.firstSeen)}</TableCell>
                <TableCell className={`${CELL} tabular-nums text-muted-foreground`} title={g.lastSeen}>{formatDateTime(g.lastSeen)}</TableCell>
                <TableCell className={CELL} data-testid="recurring-top-nodes">
                  <div className="flex flex-col gap-0.5">
                    {g.topNodes.map(n => (
                      <span key={n.nodeId} className="whitespace-nowrap">
                        {n.nodeUuid
                          ? <Link href={`/nodes/${n.nodeUuid}`} onClick={ev => ev.stopPropagation()} className="hover:underline">{n.hostname || n.nodeId}</Link>
                          : <span>{n.nodeId}</span>}
                        <span className="ml-1.5 tabular-nums text-xs text-muted-foreground">{formatNumber(n.events)}</span>
                      </span>
                    ))}
                  </div>
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}

type T = (key: string, params?: Record<string, string | number>) => string;

/** Event log: the provider ("Service Control Manager"); security: the event ("Process started") */
function groupLabel(t: T, g: RecurringGroup): string {
  if (g.source === "eventlog") return g.provider || g.log || t("eventsPage.sources.eventlog");
  const key = `eventsPage.labels.${g.type.replace(/\./g, "_")}`;
  const text = t(key);
  return text === key ? g.type : text;
}

/** "System log", "Application log", another log by its name, "Security" */
function sourceLabel(t: T, g: RecurringGroup): string {
  if (g.source !== "eventlog") return t(`eventsPage.sources.${g.source}`);
  const key = `eventsPage.labels.${g.type.replace(/\./g, "_")}`;
  const text = t(key);
  return text === key ? (g.log || t("eventsPage.sources.eventlog")) : text;
}
