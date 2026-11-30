/**
 * The Events page's Recurring view (GET /api/v1/events/recurring, backend/event_recurring.py):
 * the events of a time range grouped by source, log or type, provider and event ID.
 *
 * Its filters share the list's URL names, so switching views keeps the time range and sources:
 *   /events?view=recurring&range=7d&source=eventlog&sort=events&service_logons=1
 */
import { normalizeEventIds } from "@/lib/event-search";

export const RECURRING_SOURCES = ["eventlog", "security"] as const;
export type RecurringSource = (typeof RECURRING_SOURCES)[number];
export const RECURRING_RANGES = ["1h", "24h", "7d", "30d"] as const;
export type RecurringRange = (typeof RECURRING_RANGES)[number];
export const RECURRING_SORTS = ["nodes", "events"] as const;
export type RecurringSort = (typeof RECURRING_SORTS)[number];

export interface RecurringFilters {
  range: RecurringRange;
  sources: RecurringSource[];   // empty: both
  sort: RecurringSort;
  serviceLogons: boolean;
}

export const DEFAULT_RECURRING: RecurringFilters = { range: "24h", sources: [], sort: "nodes", serviceLogons: false };

export interface RecurringNode {
  nodeId: string;
  nodeUuid: string | null;
  hostname: string | null;
  events: number;
}

export interface RecurringGroup {
  source: RecurringSource;
  log: string | null;          // event log: "System"
  provider: string | null;     // event log: "Service Control Manager"
  type: string;                // "eventlog.system", "process.create"
  eventId: number | string | null;
  severity: string | null;
  levelName: string | null;
  events: number;
  nodes: number;
  firstSeen: string;
  lastSeen: string;
  topNodes: RecurringNode[];
  message: string | null;      // event log: the newest message of the group
}

export interface RecurringSourceInfo {
  source: RecurringSource;
  ms: number;
  stopped: boolean;
  since?: string;
  until?: string;
  countedSince?: string | null;
  groups?: number;
}

export interface RecurringResult {
  groups: RecurringGroup[];
  since: string;
  until: string;
  sort: RecurringSort;
  serviceLogons: boolean;
  total: number;
  stopped: boolean;
  stoppedSources: RecurringSource[];
  message: string | null;
  sources: RecurringSourceInfo[];
}

export function recurringFromParams(params: URLSearchParams): RecurringFilters {
  const range = params.get("range");
  const sort = params.get("sort");
  const sources = (params.get("source") || "").split(",").map(s => s.trim().toLowerCase());
  return {
    range: (RECURRING_RANGES as readonly string[]).includes(range || "") ? range as RecurringRange : DEFAULT_RECURRING.range,
    sources: RECURRING_SOURCES.filter(s => sources.includes(s)),
    sort: (RECURRING_SORTS as readonly string[]).includes(sort || "") ? sort as RecurringSort : DEFAULT_RECURRING.sort,
    serviceLogons: params.get("service_logons") === "1",
  };
}

/** The view's URL: `view=recurring` and the filters that differ from the defaults; other parameters
 * (the list's search, node, ...) are dropped, they do not apply here. */
export function recurringToParams(f: RecurringFilters): URLSearchParams {
  const p = new URLSearchParams({ view: "recurring" });
  if (f.range !== DEFAULT_RECURRING.range) p.set("range", f.range);
  if (f.sources.length && f.sources.length < RECURRING_SOURCES.length) p.set("source", f.sources.join(","));
  if (f.sort !== DEFAULT_RECURRING.sort) p.set("sort", f.sort);
  if (f.serviceLogons) p.set("service_logons", "1");
  return p;
}

export function recurringApiQuery(f: RecurringFilters): URLSearchParams {
  const p = new URLSearchParams({ range: f.range, sort: f.sort });
  if (f.sources.length) p.set("source", f.sources.join(","));
  if (f.serviceLogons) p.set("service_logons", "true");
  return p;
}

/** A local "YYYY-MM-DDTHH:mm" (the list's custom range); `up` rounds up to the next minute */
export function localMinute(iso: string, up = false): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  if (up && (d.getSeconds() || d.getMilliseconds())) d.setSeconds(60, 0);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** The logs the list's type filter knows (others are found by event ID and provider) */
const LIST_LOG_TYPES = ["eventlog.system", "eventlog.application", "eventlog.security"];
/** The security categories the list's type filter knows */
const LIST_SECURITY_TYPES = ["logon", "process", "network", "registry", "service"];

/**
 * The Events list with this group's events, over the range the group was counted in (custom range).
 * Event log: the log (when the list knows it), the event ID and the provider as search text (the
 * search finds the provider; an event ID is not unique across providers). Security: the category,
 * or the exact type when the event has no ID, and the event ID.
 */
export function listHref(g: RecurringGroup, result: Pick<RecurringResult, "sources" | "since" | "until" | "serviceLogons">): string {
  const info = result.sources.find(s => s.source === g.source);
  const p = new URLSearchParams({ source: g.source });
  const id = g.eventId === null || g.eventId === undefined ? "" : normalizeEventIds(String(g.eventId));
  if (g.source === "eventlog") {
    if (LIST_LOG_TYPES.includes(g.type)) p.set("type", g.type);
    if (g.provider) p.set("q", g.provider);
  } else {
    const category = g.type.split(".")[0];
    if (id && LIST_SECURITY_TYPES.includes(category)) p.set("type", category);
    else if (/^[a-z0-9_.-]{1,64}$/.test(g.type)) p.set("type", g.type);
    if (result.serviceLogons) p.set("service_logons", "1");
  }
  if (id) p.set("event_id", id);
  p.set("range", "custom");
  p.set("from", localMinute(info?.since || result.since));
  p.set("to", localMinute(info?.until || result.until, true));
  return `/events?${p}`;
}
