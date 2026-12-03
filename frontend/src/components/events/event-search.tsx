"use client";

import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { DecodedPowerShell } from "@/components/decoded-powershell";
import Link from "next/link";
import { Check, ChevronDown, Clock, ChevronLeft, ChevronRight, ChevronRight as ChevronClosed, CircleHelp, Copy, Download, Loader2, Search, ShieldAlert, SlidersHorizontal, X } from "lucide-react";
import { getAuthHeader } from "@/lib/auth-context";
import { API_URL } from "@/lib/api-config";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { ClearButton } from "@/components/ui/clear-button";
import { formatDateTime } from "@/lib/format";
import { toTsv } from "@/lib/download";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { JsonDetails } from "@/components/JsonDetails";
import {
  apiQuery, EMPTY_FILTERS, EVENT_ID_PRESETS, normalizeEventIds, EVENT_SOURCES, EVENT_TYPE_GROUPS, filtersFromParams, filtersToParams,
  RANGES, SEARCH_PAUSE_MS, searchReady, SEVERITIES, severityAndAbove, startedByAgent,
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
  // The answer to which request (its key) and how it ended; loading = the current request has no answer yet.
  // Derived instead of set in the fetch effect: no extra render per search.
  const [settled, setSettled] = useState<{ key: string | null; error: string | null }>({ key: null, error: null });
  // An export that failed: shown until the next search
  const [exportError, setExportError] = useState<{ key: string | null; message: string } | null>(null);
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

  const update = useCallback((patch: Partial<EventFilters>) => {
    setFilters(prev => ({ ...prev, ...patch }));
    setCursors([null]);
    setExpanded(null);
  }, []);

  // The URL follows the filters - replaceState like useTabParam: a filter change adds no history entry,
  // Back leaves the page. Not before the filters were read from it.
  useEffect(() => {
    if (!syncUrl || !ready) return;
    const url = new URL(window.location.href);
    const search = filtersToParams(filters, url.searchParams).toString();
    const next = url.pathname + (search ? `?${search}` : "") + url.hash;
    if (next !== url.pathname + url.search + url.hash) window.history.replaceState(window.history.state, "", next);
  }, [filters, syncUrl, ready]);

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
  const requestKey = ready ? JSON.stringify([filters, cursor, fixedNode ?? null]) : null;
  const loading = requestKey !== null && settled.key !== requestKey;
  const error = (settled.key === requestKey ? settled.error : null)
    ?? (exportError && exportError.key === requestKey ? exportError.message : null);

  useEffect(() => {
    if (requestKey === null) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const query = apiQuery(filters, { cursor, fixedNode });
    apiClient.richGet<EventSearchResult>(`/events/search?${query}`, { signal: controller.signal, showErrorToast: false })
      .then(res => {
        if (controller.signal.aborted) return;
        if (res.ok && res.data) setResult(res.data);
        setSettled({ key: requestKey, error: res.ok && res.data ? null : res.error || t("eventsPage.loadFailed") });
      })
      .catch(() => {
        if (!controller.signal.aborted) setSettled({ key: requestKey, error: t("eventsPage.loadFailed") });
      });
    return () => controller.abort();
    // requestKey changes exactly when filters, cursor or fixedNode do
  }, [requestKey, filters, cursor, fixedNode, t]);

  const cancel = () => {
    abortRef.current?.abort();
    setSettled({ key: requestKey, error: t("eventsPage.cancelled") });
  };

  const toggleSource = (s: EventSource) =>
    update({ sources: filters.sources.includes(s) ? filters.sources.filter(x => x !== s) : [...filters.sources, s] });
  const toggleSeverity = (s: Severity) =>
    update({ severities: filters.severities.includes(s) ? filters.severities.filter(x => x !== s) : [...filters.severities, s] });

  const [filtersOpen, setFiltersOpen] = useState(false);
  const [eventIdInput, setEventIdInput] = useState(filters.eventIds);
  // the field follows the filter when it changes elsewhere (URL, chip, quick filter): adjusted while rendering,
  // React's pattern for state that follows a prop (no effect, no extra render)
  const [eventIdsShown, setEventIdsShown] = useState(filters.eventIds);
  if (eventIdsShown !== filters.eventIds) {
    setEventIdsShown(filters.eventIds);
    setEventIdInput(filters.eventIds);
  }
  const [copied, setCopied] = useState<string | null>(null);
  const [exporting, setExporting] = useState<"csv" | "json" | null>(null);

  // Troubleshooting: everything on the event's node in the minutes around it, all sources
  const showAround = (e: EventRow) => {
    const at = new Date(e.ts).getTime();
    update({
      ...EMPTY_FILTERS,
      node: fixedNode ? "" : (e.hostname || e.nodeId),
      range: "custom",
      from: localInput(new Date(at - AROUND_MS)),
      to: localInput(new Date(at + AROUND_MS)),
      serviceLogons: true,
    });
    setSearchInput("");
    if (!fixedNode) setNodeInput(e.hostname || e.nodeId);
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const copyEvent = async (key: string, text: string) => {
    if (await copyText(text)) {
      setCopied(key);
      setTimeout(() => setCopied(c => (c === key ? null : c)), 1500);
    }
  };

  // The current view as a file: the same filters, newest first, streamed by the server (at most 50,000 rows)
  const exportView = async (format: "csv" | "json") => {
    setExporting(format);
    try {
      const query = apiQuery(filters, { fixedNode });
      query.delete("cursor");
      query.delete("limit");
      query.set("format", format);
      const res = await fetch(`${API_URL}/api/v1/events/export?${query}`, { headers: getAuthHeader() });
      if (!res.ok) {
        setExportError({ key: requestKey, message: t("eventsPage.exportFailed") });
        return;
      }
      const blob = await res.blob();
      // Named here: the API is another origin, so the browser does not show this page its
      // Content-Disposition header (CORS exposes it only on request)
      const now = new Date();
      const pad = (n: number) => String(n).padStart(2, "0");
      const name = `events-${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}.${format}`;
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch {
      setExportError({ key: requestKey, message: t("eventsPage.exportFailed") });
    } finally {
      setExporting(null);
    }
  };

  // Active filters as removable chips next to the Filter button
  const presetLabel = (ids: string) => {
    const preset = EVENT_ID_PRESETS.find(p => p.ids === ids);
    return preset ? t(`eventsPage.${preset.key}`) : null;
  };
  const active: { key: string; label: string; clear: () => void }[] = [
    ...filters.sources.map(src => ({ key: `source-${src}`, label: t(`eventsPage.sources.${src}`), clear: () => toggleSource(src) })),
    ...(filters.type ? [{ key: "type", label: t(`eventsPage.types.${filters.type.replace(".", "_")}`), clear: () => update({ type: "" }) }] : []),
    ...filters.severities.map(sev => ({ key: `severity-${sev}`, label: t(`eventsPage.severities.${sev}`), clear: () => toggleSeverity(sev) })),
    ...(filters.eventIds ? [{ key: "event-ids", label: presetLabel(filters.eventIds) ?? `${t("eventsPage.columns.eventId")} ${filters.eventIds.replace(/,/g, ", ")}`, clear: () => update({ eventIds: "" }) }] : []),
    ...(filters.serviceLogons ? [{ key: "service-logons", label: t("eventsPage.serviceLogons"), clear: () => update({ serviceLogons: false }) }] : []),
    ...(filters.hideAgentProcesses ? [{ key: "hide-agent", label: t("eventsPage.hideAgentProcesses"), clear: () => update({ hideAgentProcesses: false }) }] : []),
  ];

  const events = result?.events ?? [];
  // The rows shown (this page, the current filters) as tab-separated text: for a ticket or a
  // spreadsheet; the node is named even on a node page, the details in full (the table cuts them)
  const rowsText = () => toTsv(
    ["time", "severity", "source", "node", "event", "eventId", "user", "details"].map(c => t(`eventsPage.columns.${c}`)),
    events.map(e => [e.ts, t(`eventsPage.severities.${e.severity}`), sourceLabel(t, e), e.hostname || e.nodeId,
      eventLabel(t, e), e.eventId ?? "", e.user ?? "", summary(e)]));
  const chip = (on: boolean) =>
    `rounded-md border px-2 py-1 text-xs transition-colors ${on ? "border-foreground/40 bg-muted text-foreground" : "border-border text-muted-foreground hover:text-foreground"}`;

  return (
    <div className="space-y-4">
      {/* Search first: the one field that matters, with the time range beside it. A line below
          separates the search and its filters from the results. */}
      <div className="space-y-2 border-b pb-4" data-testid="events-controls">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[18rem] flex-1">
            <Search className="absolute left-3 top-1/2 h-5 w-5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
            <input
              value={searchInput}
              onChange={e => setSearchInput(e.target.value)}
              onKeyDown={e => {
                if (e.key === "Enter") update({ q: searchInput });
                if (e.key === "Escape" && searchInput) { setSearchInput(""); update({ q: "" }); }
              }}
              placeholder={t("eventsPage.searchPlaceholder")}
              aria-label={t("eventsPage.search")}
              data-testid="events-search"
              autoFocus={!fixedNode}
              className="h-11 w-full rounded-lg border bg-background pl-10 pr-10 text-base focus:outline-none focus:ring-2 focus:ring-ring"
            />
            {searchInput && (
              <ClearButton label={t("eventsPage.clearSearch")} testId="events-search-clear" size="h-5 w-5"
                onClick={() => { setSearchInput(""); update({ q: "" }); }} />
            )}
          </div>
          <select
            value={filters.range}
            onChange={e => update({ range: e.target.value as RangeKey })}
            aria-label={t("eventsPage.range")}
            data-testid="events-range"
            className="h-11 rounded-lg border bg-background px-3 text-sm"
          >
            {RANGES.map(r => <option key={r} value={r}>{t(`eventsPage.ranges.${r}`)}</option>)}
          </select>
          {filters.range === "custom" && (
            <>
              <input type="datetime-local" value={filters.from} onChange={e => update({ from: e.target.value })}
                aria-label={t("eventsPage.from")} className="h-11 rounded-lg border bg-background px-3 text-sm" />
              <input type="datetime-local" value={filters.to} onChange={e => update({ to: e.target.value })}
                aria-label={t("eventsPage.to")} className="h-11 rounded-lg border bg-background px-3 text-sm" />
            </>
          )}
        </div>

        {/* One quiet row: node, the Filter button with the active filters as chips, export */}
        <div className="flex flex-wrap items-center gap-2 text-sm">
          {!fixedNode && (
            <div className="relative flex items-center gap-1">
              <input
                value={nodeInput}
                onChange={e => setNodeInput(e.target.value)}
                placeholder={t("eventsPage.nodePlaceholder")}
                aria-label={t("eventsPage.node")}
                data-testid="events-node"
                className="h-8 w-52 rounded-md border bg-background pl-3 pr-8 text-sm focus:outline-none focus:ring-1 focus:ring-ring"
              />
              {nodeInput && (
                <ClearButton label={t("eventsPage.clearNode")} testId="events-node-clear" offset="right-7"
                  onClick={() => { setNodeInput(""); update({ node: "" }); }} />
              )}
              <span title={t("securityEvents.nodeFilterHelp")} aria-label={t("securityEvents.nodeFilterHelp")} className="text-muted-foreground">
                <CircleHelp className="h-4 w-4" aria-hidden="true" />
              </span>
            </div>
          )}
          <div className="relative">
          <input
            value={eventIdInput}
            onChange={e => setEventIdInput(e.target.value)}
            onKeyDown={e => { if (e.key === "Enter") update({ eventIds: normalizeEventIds(eventIdInput) }); }}
            onBlur={() => { const ids = normalizeEventIds(eventIdInput); if (ids !== filters.eventIds) update({ eventIds: ids }); }}
            placeholder={t("eventsPage.eventIdPlaceholder")}
            aria-label={t("eventsPage.columns.eventId")}
            data-testid="events-event-id"
            inputMode="numeric"
            className="h-8 w-40 rounded-md border bg-background pl-3 pr-8 text-sm focus:outline-none focus:ring-1 focus:ring-ring"
          />
          {eventIdInput && (
            <ClearButton label={t("eventsPage.clearEventId")} testId="events-event-id-clear"
              onClick={() => { setEventIdInput(""); update({ eventIds: "" }); }} />
          )}
          </div>
          <button type="button" onClick={() => setFiltersOpen(o => !o)} aria-expanded={filtersOpen} data-testid="events-filters-toggle"
            className="flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-sm text-muted-foreground hover:text-foreground">
            <SlidersHorizontal className="h-4 w-4" aria-hidden="true" />{t("eventsPage.filters")}
            {active.length > 0 && <span className="text-foreground">({active.length})</span>}
          </button>
          {active.map(a => (
            <button key={a.key} type="button" onClick={a.clear} data-testid="events-active-filter"
              className="flex h-7 items-center gap-1 rounded-md border border-foreground/30 bg-muted px-2 text-xs"
              aria-label={t("eventsPage.removeFilter", { name: a.label })}>
              {a.label}<X className="h-3 w-3" aria-hidden="true" />
            </button>
          ))}
          <div className="ml-auto flex items-center gap-1">
            <button type="button" onClick={() => copyEvent("rows", rowsText())} disabled={events.length === 0}
              data-testid="events-copy-rows" title={t("eventsPage.copyRowsHelp")}
              className="flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-sm text-muted-foreground hover:text-foreground disabled:opacity-50">
              {copied === "rows" ? <Check className="h-4 w-4" aria-hidden="true" /> : <Copy className="h-4 w-4" aria-hidden="true" />}
              {copied === "rows" ? t("eventsPage.copiedRows", { count: events.length }) : t("eventsPage.copyRows")}
            </button>
            {(["csv", "json"] as const).map(format => (
              <button key={format} type="button" onClick={() => exportView(format)} disabled={exporting !== null}
                data-testid={`events-export-${format}`} title={t("eventsPage.exportHelp")}
                className="flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-sm text-muted-foreground hover:text-foreground disabled:opacity-50">
                {exporting === format ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> : <Download className="h-4 w-4" aria-hidden="true" />}
                {t(`eventsPage.export.${format}`)}
              </button>
            ))}
          </div>
        </div>

        {filtersOpen && (
          <div className="rounded-md border p-3" data-testid="events-filters">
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
          {EVENT_ID_PRESETS.map(preset => (
            <button key={preset.key} type="button" onClick={() => update({ eventIds: filters.eventIds === preset.ids ? "" : preset.ids })}
              aria-pressed={filters.eventIds === preset.ids} title={t(`eventsPage.${preset.key}Help`)}
              className={chip(filters.eventIds === preset.ids)} data-testid={`events-${preset.key}`}>
              {t(`eventsPage.${preset.key}`)}
            </button>
          ))}
          <label className="flex items-center gap-1.5 text-sm text-muted-foreground" title={t("eventsPage.serviceLogonsHelp")}>
            <input type="checkbox" checked={filters.serviceLogons} onChange={e => update({ serviceLogons: e.target.checked })}
              data-testid="events-service-logons" />
            {t("eventsPage.serviceLogons")}
          </label>
          <label className="flex items-center gap-1.5 text-sm text-muted-foreground" title={t("eventsPage.hideAgentProcessesHelp")}>
            <input type="checkbox" checked={filters.hideAgentProcesses} onChange={e => update({ hideAgentProcesses: e.target.checked })}
              data-testid="events-hide-agent" />
            {t("eventsPage.hideAgentProcesses")}
          </label>
        </div>
          </div>
        )}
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
            <TableHead className={HEAD}>{t("eventsPage.columns.eventId")}</TableHead>
            <TableHead className={HEAD}>{t("eventsPage.columns.user")}</TableHead>
            <TableHead className={HEAD}>{t("eventsPage.columns.details")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody className="border-b">
          {events.length === 0 && !loading ? (
            <TableRow className="hover:bg-transparent">
              <TableCell colSpan={fixedNode ? 8 : 9} className="py-3 text-sm text-muted-foreground">
                {filters.q || filters.node || filters.type || filters.severities.length || filters.sources.length
                  ? t("eventsPage.noMatches") : t("eventsPage.noEvents")}
                {/* the Windows Security log holds only failure audits here: say where the rest is */}
                {filters.type === "eventlog.security" && (
                  <p className="mt-1 text-xs" data-testid="events-security-log-hint">{t("eventsPage.securityLogHint")}</p>
                )}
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
                    {eventLabel(t, e)}
                    {startedByAgent(e) && (
                      <span className="ml-2 text-xs text-muted-foreground" title={t("eventsPage.byAgentHelp")} data-testid="events-by-agent">
                        {t("eventsPage.byAgent")}
                      </span>
                    )}
                  </TableCell>
                  <TableCell className={`${CELL} font-mono tabular-nums text-muted-foreground`} data-testid="events-event-id-cell">
                    {e.eventId ? (
                      <button type="button" title={t("eventsPage.filterEventId", { id: String(e.eventId) })}
                        onClick={ev => { ev.stopPropagation(); update({ eventIds: String(e.eventId) }); }} className="hover:text-foreground hover:underline">
                        {e.eventId}
                      </button>
                    ) : "-"}
                  </TableCell>
                  <TableCell className={`${CELL} text-muted-foreground`}>{e.user || "-"}</TableCell>
                  <TableCell className={`${CELL} max-w-[36rem] truncate text-muted-foreground`} title={summary(e)}>{summary(e)}</TableCell>
                </TableRow>
                {open && (
                  <TableRow className="hover:bg-transparent">
                    <TableCell colSpan={fixedNode ? 8 : 9} className="whitespace-normal bg-muted/20 px-8 py-3" data-testid="events-details">
                      {e.source === "eventlog" ? (
                        <div className="space-y-2">
                          <JsonDetails groups value={{ log: e.details.logName, provider: e.details.source, level: e.details.levelName, eventId: e.eventId }} />
                          <pre className="whitespace-pre-wrap break-words font-mono text-xs [overflow-wrap:anywhere]">{String(e.details.message ?? "")}</pre>
                        </div>
                      ) : (
                        <div className="space-y-2">
                          <JsonDetails groups value={e.details} />
                          <DecodedPowerShell command={field(e.details, "process", "command_line")} />
                        </div>
                      )}
                      {e.admin && <p className="mt-2 text-xs text-muted-foreground">{t("eventsPage.adminLogonHelp")}</p>}
                      <div className="mt-3 flex items-center gap-3 text-xs">
                        <button type="button" onClick={() => showAround(e)} data-testid="events-around"
                          className="flex items-center gap-1 text-blue-400 hover:underline" title={t("eventsPage.aroundHelp")}>
                          <Clock className="h-3.5 w-3.5" aria-hidden="true" />{t("eventsPage.around")}
                        </button>
                        <button type="button" onClick={() => copyEvent(`${key}:text`, eventText(t, e))} data-testid="events-copy"
                          className="flex items-center gap-1 text-blue-400 hover:underline">
                          {copied === `${key}:text` ? <Check className="h-3.5 w-3.5" aria-hidden="true" /> : <Copy className="h-3.5 w-3.5" aria-hidden="true" />}
                          {copied === `${key}:text` ? t("eventsPage.copied") : t("eventsPage.copy")}
                        </button>
                        <button type="button" onClick={() => copyEvent(`${key}:json`, JSON.stringify(e, null, 2))} data-testid="events-copy-json"
                          className="flex items-center gap-1 text-blue-400 hover:underline">
                          {copied === `${key}:json` ? <Check className="h-3.5 w-3.5" aria-hidden="true" /> : <Copy className="h-3.5 w-3.5" aria-hidden="true" />}
                          {copied === `${key}:json` ? t("eventsPage.copied") : t("eventsPage.copyJson")}
                        </button>
                      </div>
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

/** Copies text. navigator.clipboard needs a secure context (HTTPS or localhost); Octofleet often runs
 * on plain HTTP in a LAN, so a hidden textarea with execCommand("copy") is the fallback. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch { /* fall back below */ }
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { ok = false; }
  area.remove();
  return ok;
}

function flatten(value: unknown, prefix = ""): [string, string][] {
  if (value === null || value === undefined || value === "") return [];
  if (typeof value !== "object" || Array.isArray(value)) return [[prefix, Array.isArray(value) ? value.join(", ") : String(value)]];
  return Object.entries(value as Record<string, unknown>).flatMap(([k, v]) => flatten(v, prefix ? `${prefix}.${k}` : k));
}

/** One event as readable text for the clipboard: the row's columns, then every detail field */
export function eventText(t: T, e: EventRow): string {
  const lines = [
    `${t("eventsPage.columns.time")}: ${e.ts}`,
    `${t("eventsPage.columns.severity")}: ${t(`eventsPage.severities.${e.severity}`)}`,
    `${t("eventsPage.columns.source")}: ${sourceLabel(t, e)}`,
    `${t("eventsPage.columns.node")}: ${e.hostname || e.nodeId}`,
    `${t("eventsPage.columns.event")}: ${eventLabel(t, e)}${e.eventId ? ` (${e.eventId})` : ""}`,
  ];
  if (e.user) lines.push(`${t("eventsPage.columns.user")}: ${e.user}`);
  for (const [k, v] of flatten(e.details)) lines.push(`${k}: ${v}`);
  return lines.join("\n");
}

/** "Events around this one": this many minutes before and after */
const AROUND_MS = 10 * 60_000;

/** A Date as the datetime-local value "YYYY-MM-DDTHH:mm" in the browser's time zone */
function localInput(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
