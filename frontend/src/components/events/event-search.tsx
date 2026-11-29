"use client";

import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ChevronDown, ChevronLeft, ChevronRight, ChevronRight as ChevronClosed, CircleHelp, Loader2, Search, ShieldAlert, X } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { JsonDetails } from "@/components/JsonDetails";
import {
  apiQuery, EMPTY_FILTERS, EVENT_SOURCES, EVENT_TYPE_GROUPS, filtersFromParams, filtersToParams,
  RANGES, SEARCH_PAUSE_MS, searchReady, SEVERITIES, severityAndAbove,
  type EventFilters, type EventRow, type EventSearchResult, type EventSource, type RangeKey, type Severity,
} from "@/lib/event-search";

/**
 * The event list of the Events page: one search over security events, the Windows event log and
 * file audit, newest first, with filters in the URL and keyset paging (Older / Newer).
 *
 * `fixedNode` shows one node's events (the node page's Events tab): the node filter is fixed and
 * hidden. `syncUrl` keeps the filters in the page URL (the Events page; a tab keeps its own).
 */
export function EventSearch({ fixedNode, syncUrl = false }: { fixedNode?: string; syncUrl?: boolean }) {
  const { t } = useI18n();
  const [filters, setFilters] = useState<EventFilters>(EMPTY_FILTERS);
  const [ready, setReady] = useState(!syncUrl);
  const [searchInput, setSearchInput] = useState("");
  const [nodeInput, setNodeInput] = useState("");
  const [result, setResult] = useState<EventSearchResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Keyset paging: the cursors of the pages before this one (Newer goes back one)
  const [cursors, setCursors] = useState<(string | null)[]>([null]);
  const [expanded, setExpanded] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  // Filters from the URL, and again on Back/Forward
  useEffect(() => {
    if (!syncUrl) return;
    const read = () => {
      const f = filtersFromParams(new URLSearchParams(window.location.search));
      setFilters(f);
      setSearchInput(f.q);
      setNodeInput(f.node);
      setCursors([null]);
      setReady(true);
    };
    read();
    window.addEventListener("popstate", read);
    return () => window.removeEventListener("popstate", read);
  }, [syncUrl]);

  const filtersRef = useRef(filters);
  filtersRef.current = filters;
  const update = useCallback((patch: Partial<EventFilters>) => {
    const next = { ...filtersRef.current, ...patch };
    filtersRef.current = next;
    setFilters(next);
    if (syncUrl) {
      // replaceState like useTabParam: a filter change adds no history entry, Back leaves the page
      const url = new URL(window.location.href);
      const search = filtersToParams(next, url.searchParams).toString();
      window.history.replaceState(window.history.state, "", url.pathname + (search ? `?${search}` : "") + url.hash);
    }
    setCursors([null]);
    setExpanded(null);
  }, [syncUrl]);

  // Search text: after a pause once it has enough characters (Enter searches at once)
  useEffect(() => {
    if (searchInput === filters.q || !searchReady(searchInput)) return;
    const timer = setTimeout(() => update({ q: searchInput }), SEARCH_PAUSE_MS);
    return () => clearTimeout(timer);
  }, [searchInput, filters.q, update]);

  useEffect(() => {
    if (fixedNode || nodeInput === filters.node) return;
    const timer = setTimeout(() => update({ node: nodeInput }), SEARCH_PAUSE_MS);
    return () => clearTimeout(timer);
  }, [nodeInput, filters.node, fixedNode, update]);

  const cursor = cursors[cursors.length - 1];

  useEffect(() => {
    if (!ready) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setLoading(true);
    setError(null);
    const query = apiQuery(filters, { cursor, fixedNode });
    apiClient.richGet<EventSearchResult>(`/events/search?${query}`, { signal: controller.signal, showErrorToast: false })
      .then(res => {
        if (controller.signal.aborted) return;
        if (res.ok && res.data) setResult(res.data);
        else setError(res.error || t("eventsPage.loadFailed"));
        setLoading(false);
      });
    return () => controller.abort();
  }, [ready, filters, cursor, fixedNode, t]);

  const cancel = () => {
    abortRef.current?.abort();
    setLoading(false);
    setError(t("eventsPage.cancelled"));
  };

  const toggleSource = (s: EventSource) =>
    update({ sources: filters.sources.includes(s) ? filters.sources.filter(x => x !== s) : [...filters.sources, s] });
  const toggleSeverity = (s: Severity) =>
    update({ severities: filters.severities.includes(s) ? filters.severities.filter(x => x !== s) : [...filters.severities, s] });

  const events = result?.events ?? [];
  const chip = (on: boolean) =>
    `rounded-md border px-2 py-1 text-xs transition-colors ${on ? "border-foreground/40 bg-muted text-foreground" : "border-border text-muted-foreground hover:text-foreground"}`;

  return (
    <div className="space-y-4">
      {/* Search and filters */}
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[16rem] flex-1">
            <Search className="absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
            <input
              value={searchInput}
              onChange={e => setSearchInput(e.target.value)}
              onKeyDown={e => { if (e.key === "Enter") update({ q: searchInput }); }}
              placeholder={t("eventsPage.searchPlaceholder")}
              aria-label={t("eventsPage.search")}
              data-testid="events-search"
              className="h-9 w-full rounded-md border bg-background pl-8 pr-3 text-sm focus:outline-none focus:ring-1 focus:ring-ring"
            />
          </div>
          {!fixedNode && (
            <div className="relative flex items-center gap-1">
              <input
                value={nodeInput}
                onChange={e => setNodeInput(e.target.value)}
                placeholder={t("eventsPage.nodePlaceholder")}
                aria-label={t("eventsPage.node")}
                data-testid="events-node"
                className="h-9 w-56 rounded-md border bg-background px-3 text-sm focus:outline-none focus:ring-1 focus:ring-ring"
              />
              <span title={t("securityEvents.nodeFilterHelp")} aria-label={t("securityEvents.nodeFilterHelp")} className="text-muted-foreground">
                <CircleHelp className="h-4 w-4" aria-hidden="true" />
              </span>
            </div>
          )}
          <select
            value={filters.range}
            onChange={e => update({ range: e.target.value as RangeKey })}
            aria-label={t("eventsPage.range")}
            data-testid="events-range"
            className="h-9 rounded-md border bg-background px-2 text-sm"
          >
            {RANGES.map(r => <option key={r} value={r}>{t(`eventsPage.ranges.${r}`)}</option>)}
          </select>
          {filters.range === "custom" && (
            <>
              <input type="datetime-local" value={filters.from} onChange={e => update({ from: e.target.value })}
                aria-label={t("eventsPage.from")} className="h-9 rounded-md border bg-background px-2 text-sm" />
              <input type="datetime-local" value={filters.to} onChange={e => update({ to: e.target.value })}
                aria-label={t("eventsPage.to")} className="h-9 rounded-md border bg-background px-2 text-sm" />
            </>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm">
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={t("eventsPage.source")}>
            <span className="mr-1 text-xs uppercase tracking-wide text-muted-foreground">{t("eventsPage.source")}</span>
            {EVENT_SOURCES.map(s => (
              <button key={s} type="button" aria-pressed={filters.sources.includes(s)} onClick={() => toggleSource(s)}
                className={chip(filters.sources.includes(s))} data-testid={`events-source-${s}`}>
                {t(`eventsPage.sources.${s}`)}
              </button>
            ))}
          </div>
          <label className="flex items-center gap-1.5">
            <span className="text-xs uppercase tracking-wide text-muted-foreground">{t("eventsPage.type")}</span>
            <select value={filters.type} onChange={e => update({ type: e.target.value })} data-testid="events-type"
              className="h-8 rounded-md border bg-background px-2 text-sm">
              <option value="">{t("eventsPage.allTypes")}</option>
              {EVENT_TYPE_GROUPS.filter(g => !filters.sources.length || filters.sources.includes(g.source)).map(g => (
                <optgroup key={g.source} label={t(`eventsPage.sources.${g.source}`)}>
                  {g.types.map(type => <option key={type} value={type}>{t(`eventsPage.types.${type.replace(".", "_")}`)}</option>)}
                </optgroup>
              ))}
            </select>
          </label>
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={t("eventsPage.severity")}>
            <span className="mr-1 text-xs uppercase tracking-wide text-muted-foreground">{t("eventsPage.severity")}</span>
            {SEVERITIES.map(s => (
              <button key={s} type="button" aria-pressed={filters.severities.includes(s)} onClick={() => toggleSeverity(s)}
                className={chip(filters.severities.includes(s))} data-testid={`events-severity-${s}`}>
                {t(`eventsPage.severities.${s}`)}
              </button>
            ))}
            <button type="button" onClick={() => update({ severities: severityAndAbove("high") })}
              className="ml-1 text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline">
              {t("eventsPage.highAndAbove")}
            </button>
          </div>
          <label className="flex items-center gap-1.5 text-sm text-muted-foreground" title={t("eventsPage.serviceLogonsHelp")}>
            <input type="checkbox" checked={filters.serviceLogons} onChange={e => update({ serviceLogons: e.target.checked })}
              data-testid="events-service-logons" />
            {t("eventsPage.serviceLogons")}
          </label>
        </div>
      </div>

      {/* State line: loading with cancel, search stopped, errors */}
      <div className="flex min-h-6 flex-wrap items-center gap-3 text-sm" aria-live="polite">
        {loading ? (
          <>
            <span className="flex items-center gap-2 text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />{t("eventsPage.searching")}</span>
            <button type="button" onClick={cancel} className="flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs hover:bg-muted" data-testid="events-cancel">
              <X className="h-3.5 w-3.5" aria-hidden="true" />{t("common.cancel")}
            </button>
          </>
        ) : error ? (
          <span className="text-red-400">{error}</span>
        ) : result ? (
          <span className="text-muted-foreground">
            {t("eventsPage.rangeLine", { since: formatDateTime(result.since), until: formatDateTime(result.until) })}
          </span>
        ) : null}
        {!loading && result?.stopped && (
          <span className="flex items-center gap-1.5 text-amber-400" data-testid="events-stopped">
            <ShieldAlert className="h-4 w-4" aria-hidden="true" />
            {t("eventsPage.stopped", { sources: result.stoppedSources.map(s => t(`eventsPage.sources.${s}`)).join(", ") })}
          </span>
        )}
      </div>

      {/* The list */}
      <Table data-testid="events-table">
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead className="h-8 w-6 px-1" />
            <TableHead className={HEAD}>{t("eventsPage.columns.time")}</TableHead>
            <TableHead className={HEAD}>{t("eventsPage.columns.severity")}</TableHead>
            <TableHead className={HEAD}>{t("eventsPage.columns.source")}</TableHead>
            {!fixedNode && <TableHead className={HEAD}>{t("eventsPage.columns.node")}</TableHead>}
            <TableHead className={HEAD}>{t("eventsPage.columns.event")}</TableHead>
            <TableHead className={HEAD}>{t("eventsPage.columns.user")}</TableHead>
            <TableHead className={HEAD}>{t("eventsPage.columns.details")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody className="border-b">
          {events.length === 0 && !loading ? (
            <TableRow className="hover:bg-transparent">
              <TableCell colSpan={fixedNode ? 7 : 8} className="py-3 text-sm text-muted-foreground">
                {filters.q || filters.node || filters.type || filters.severities.length || filters.sources.length
                  ? t("eventsPage.noMatches") : t("eventsPage.noEvents")}
              </TableCell>
            </TableRow>
          ) : events.map(e => {
            const key = `${e.source}:${e.id}`;
            const open = expanded === key;
            return (
              <Fragment key={key}>
                <TableRow data-testid="events-row" className="cursor-pointer text-sm" onClick={() => setExpanded(open ? null : key)}>
                  <TableCell className={`${CELL} w-6 px-1 text-muted-foreground`}>
                    {open ? <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" /> : <ChevronClosed className="h-3.5 w-3.5" aria-hidden="true" />}
                  </TableCell>
                  <TableCell className={`${CELL} tabular-nums text-muted-foreground`} title={e.ts}>{formatDateTime(e.ts)}</TableCell>
                  <TableCell className={CELL}><SeverityText severity={e.severity} /></TableCell>
                  <TableCell className={`${CELL} text-muted-foreground`} data-testid="events-source">{sourceLabel(t, e)}</TableCell>
                  {!fixedNode && (
                    <TableCell className={CELL}>
                      {e.nodeUuid ? (
                        <Link href={`/nodes/${e.nodeUuid}`} onClick={ev => ev.stopPropagation()} className="hover:underline">{e.hostname || e.nodeId}</Link>
                      ) : e.nodeId}
                    </TableCell>
                  )}
                  <TableCell className={CELL}>
                    <span>{eventLabel(t, e)}</span>
                    {e.eventId ? <span className="ml-1.5 font-mono text-xs text-muted-foreground">{e.eventId}</span> : null}
                  </TableCell>
                  <TableCell className={`${CELL} text-muted-foreground`}>{e.user || "-"}</TableCell>
                  <TableCell className={`${CELL} max-w-[36rem] truncate text-muted-foreground`} title={summary(e)}>{summary(e)}</TableCell>
                </TableRow>
                {open && (
                  <TableRow className="hover:bg-transparent">
                    <TableCell colSpan={fixedNode ? 7 : 8} className="whitespace-normal bg-muted/20 px-8 py-3" data-testid="events-details">
                      {e.source === "eventlog" ? (
                        <div className="space-y-2">
                          <JsonDetails groups value={{ log: e.details.logName, provider: e.details.source, level: e.details.levelName, eventId: e.eventId }} />
                          <pre className="whitespace-pre-wrap break-words font-mono text-xs">{String(e.details.message ?? "")}</pre>
                        </div>
                      ) : (
                        <JsonDetails groups value={e.details} />
                      )}
                      {e.admin && <p className="mt-2 text-xs text-muted-foreground">{t("eventsPage.adminLogonHelp")}</p>}
                    </TableCell>
                  </TableRow>
                )}
              </Fragment>
            );
          })}
        </TableBody>
      </Table>

      {/* Keyset paging */}
      <div className="flex items-center justify-between text-xs text-muted-foreground">
        <span>{t("eventsPage.page", { page: cursors.length })}</span>
        <div className="flex gap-2">
          <button type="button" disabled={cursors.length <= 1 || loading} onClick={() => setCursors(c => c.slice(0, -1))}
            className="flex items-center gap-1 rounded-md border px-2 py-1 hover:bg-muted disabled:opacity-40" data-testid="events-newer">
            <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />{t("eventsPage.newer")}
          </button>
          <button type="button" disabled={!result?.nextCursor || loading} onClick={() => result?.nextCursor && setCursors(c => [...c, result.nextCursor])}
            className="flex items-center gap-1 rounded-md border px-2 py-1 hover:bg-muted disabled:opacity-40" data-testid="events-older">
            {t("eventsPage.older")}<ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      </div>
    </div>
  );
}

const HEAD = "h-8 text-xs font-medium uppercase tracking-wide text-muted-foreground";
const CELL = "px-2 py-1.5";

type T = (key: string, params?: Record<string, string | number>) => string;

const SEVERITY_CLASS: Record<string, string> = {
  critical: "text-red-400 font-medium", high: "text-red-400", medium: "text-amber-400", low: "text-sky-400", info: "text-muted-foreground",
};

function SeverityText({ severity }: { severity: string }) {
  const { t } = useI18n();
  return <span className={SEVERITY_CLASS[severity] ?? SEVERITY_CLASS.info}>{t(`eventsPage.severities.${severity in SEVERITY_CLASS ? severity : "info"}`)}</span>;
}

/** Where an event comes from: "Security", "System log", "Application log", "File audit" */
export function sourceLabel(t: T, e: EventRow): string {
  if (e.source !== "eventlog") return t(`eventsPage.sources.${e.source}`);
  const key = `eventsPage.labels.${e.type.replace(/\./g, "_")}`;
  const text = t(key);
  return text === key ? String(e.details?.logName ?? t("eventsPage.sources.eventlog")) : text;
}

/** "Logon (with admin privileges)", "Process created", "File written"; for the event log its provider ("Service Control Manager") */
export function eventLabel(t: T, e: EventRow): string {
  if (e.admin) return t("eventsPage.labels.adminLogon");
  if (e.source === "eventlog") return String(e.details?.source || sourceLabel(t, e));
  const key = `eventsPage.labels.${e.type.replace(/\./g, "_")}`;
  const text = t(key);
  return text === key ? e.type : text;
}

function field(obj: unknown, ...path: string[]): string {
  let v: unknown = obj;
  for (const p of path) v = v && typeof v === "object" ? (v as Record<string, unknown>)[p] : undefined;
  return v === undefined || v === null || v === "" ? "" : String(v);
}

/** One line of what happened, from the fields each source has */
export function summary(e: EventRow): string {
  const d = e.details || {};
  if (e.source === "eventlog") return field(d, "message");
  if (e.source === "file") return [field(d, "path"), field(d, "processName") && `(${field(d, "processName")})`].filter(Boolean).join(" ");
  const meta = (d.metadata && typeof d.metadata === "object" ? d.metadata : {}) as Record<string, unknown>;
  const net = (d.network && typeof d.network === "object" ? d.network : {}) as Record<string, unknown>;
  const all = { ...net, ...meta, ...d } as Record<string, unknown>;
  if (e.type.startsWith("process")) return field(d, "process", "command_line") || field(d, "process", "path") || field(d, "process", "name");
  if (e.type.startsWith("logon")) return [field(all, "logon_type"), field(all, "source_ip") !== "-" && field(all, "source_ip"), field(all, "failure_reason")].filter(Boolean).join(", ");
  if (e.type.startsWith("service")) return [field(all, "display_name") || field(all, "service_name"), field(all, "previous_state") && `${field(all, "previous_state")} -> ${field(all, "state")}`].filter(Boolean).join(": ");
  if (e.type.startsWith("registry")) return [field(all, "key_path"), field(all, "value_name")].filter(Boolean).join(" \\ ");
  if (e.type.startsWith("network")) return [field(all, "local_address") && `${field(all, "local_address")}:${field(all, "local_port")}`, field(all, "remote_address") && `-> ${field(all, "remote_address")}:${field(all, "remote_port")}`, field(d, "process", "name")].filter(Boolean).join(" ");
  return "";
}
