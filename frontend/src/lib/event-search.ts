/**
 * The Events page's filters and their URL form (GET /api/v1/events/search, backend/event_search.py).
 *
 * Every filter is kept in the URL, so a reload, a shared link or Back shows the same list:
 *   /events?q=WmiApSrv&source=security&type=process&severity=high,critical&node=web-*&range=7d
 * Defaults (all sources, all types and severities, last 24 hours) are not written.
 */

export const EVENT_SOURCES = ["security", "eventlog", "file"] as const;
export type EventSource = (typeof EVENT_SOURCES)[number];

export const SEVERITIES = ["critical", "high", "medium", "low", "info"] as const;
export type Severity = (typeof SEVERITIES)[number];

export const RANGES = ["1h", "24h", "7d", "30d", "custom"] as const;
export type RangeKey = (typeof RANGES)[number];
export const DEFAULT_RANGE: RangeKey = "24h";
const RANGE_MS: Record<Exclude<RangeKey, "custom">, number> = {
  "1h": 3600_000, "24h": 86_400_000, "7d": 7 * 86_400_000, "30d": 30 * 86_400_000,
};

/** Type filter choices: a security sensor category, a Windows log, file audit (prefixes the API takes) */
export const EVENT_TYPE_GROUPS: { source: EventSource; types: string[] }[] = [
  { source: "security", types: ["logon", "process", "network", "registry", "service"] },
  { source: "eventlog", types: ["eventlog.system", "eventlog.application", "eventlog.security"] },
  { source: "file", types: ["file"] },
];

/** A search starts after this many characters (or on Enter), once typing pauses */
export const MIN_SEARCH_CHARS = 3;
export const SEARCH_PAUSE_MS = 500;

export interface EventFilters {
  q: string;
  sources: EventSource[];   // empty: all
  type: string;             // empty: all
  severities: Severity[];   // empty: all
  node: string;
  range: RangeKey;
  from: string;             // custom range, local "YYYY-MM-DDTHH:mm"
  to: string;
  serviceLogons: boolean;
  /** leave out the processes the Windows agent started itself (metadata.started_by) */
  hideAgentProcesses: boolean;
  eventIds: string;         // "1000, 1001"; empty: all
}

/** Windows event IDs of crashes and unexpected stops: application crash (1000), error report /
 * bug check (1001), .NET crash (1026), service terminated unexpectedly (7031, 7034), unexpected
 * reboot (Kernel-Power 41) and shutdown (6008) */
export const CRASH_EVENT_IDS = "1000,1001,1026,7031,7034,41,6008";

/** Windows event IDs of reboots and shutdowns: planned shutdown or restart with process, user and reason
 * (User32 1074), the reason given after an unexpected shutdown (1076), the event log starting at boot
 * (6005) and stopping at a clean shutdown (6006), the unexpected ones (6008, Kernel-Power 41) */
export const REBOOT_EVENT_IDS = "1074,1076,6005,6006,6008,41";

/** Windows event IDs of the security changes the agent forwards from the Security log (its
 * EventLogQueries allowlist): log cleared (1102), audit policy changed (4719), accounts created, enabled,
 * disabled, deleted and passwords changed or reset (4720-4726), group members added or removed (4728/4729
 * global, 4732/4733 local, 4756/4757 universal), lockout (4740), service installed (4697), scheduled task
 * created (4698) */
export const SECURITY_CHANGE_EVENT_IDS = "1102,4719,4720,4722,4723,4724,4725,4726,4728,4729,4732,4733,4756,4757,4740,4697,4698";

/** The event ID quick filters of the Filter panel, by their text key */
export const EVENT_ID_PRESETS = [
  { key: "crashes", ids: CRASH_EVENT_IDS },
  { key: "reboots", ids: REBOOT_EVENT_IDS },
  { key: "securityChanges", ids: SECURITY_CHANGE_EVENT_IDS },
] as const;

/** A process event of a process the Octofleet agent started (or one of its processes started): the agent
 * says so in the metadata, so its own PowerShell runs are not taken for someone's activity */
export function startedByAgent(e: Pick<EventRow, "source" | "details">): boolean {
  if (e.source !== "security") return false;
  const meta = e.details?.metadata;
  return !!meta && typeof meta === "object" && (meta as Record<string, unknown>).started_by === "Octofleet agent";
}

/** "1000, 1001 7031" -> "1000,1001,7031"; anything that is not an ID 0-65535 is dropped */
export function normalizeEventIds(value: string): string {
  const ids = value.split(/[\s,;]+/).filter(v => /^\d{1,5}$/.test(v) && Number(v) <= 65535);
  return Array.from(new Set(ids.map(Number))).join(",");
}

export const EMPTY_FILTERS: EventFilters = {
  q: "", sources: [], type: "", severities: [], node: "", range: DEFAULT_RANGE, from: "", to: "", serviceLogons: false,
  hideAgentProcesses: false, eventIds: "",
};

function list<T extends string>(value: string | null, allowed: readonly T[]): T[] {
  const items = (value || "").split(",").map(v => v.trim().toLowerCase()).filter(Boolean);
  return allowed.filter(a => items.includes(a));
}

export function filtersFromParams(params: URLSearchParams): EventFilters {
  const range = params.get("range") as RangeKey | null;
  return {
    q: params.get("q") || "",
    sources: list(params.get("source"), EVENT_SOURCES),
    type: (params.get("type") || "").trim().toLowerCase(),
    severities: list(params.get("severity"), SEVERITIES),
    node: params.get("node") || "",
    range: range && (RANGES as readonly string[]).includes(range) ? range : (params.get("from") ? "custom" : DEFAULT_RANGE),
    from: params.get("from") || "",
    to: params.get("to") || "",
    serviceLogons: params.get("service_logons") === "1",
    hideAgentProcesses: params.get("hide_agent") === "1",
    eventIds: normalizeEventIds(params.get("event_id") || ""),
  };
}

export function filtersToParams(f: EventFilters, base?: URLSearchParams): URLSearchParams {
  const p = new URLSearchParams(base);
  const set = (key: string, value: string) => { if (value) p.set(key, value); else p.delete(key); };
  set("q", f.q.trim());
  set("source", f.sources.length && f.sources.length < EVENT_SOURCES.length ? f.sources.join(",") : "");
  set("type", f.type);
  set("severity", f.severities.length && f.severities.length < SEVERITIES.length ? f.severities.join(",") : "");
  set("node", f.node.trim());
  set("range", f.range === DEFAULT_RANGE ? "" : f.range);
  set("from", f.range === "custom" ? f.from : "");
  set("to", f.range === "custom" ? f.to : "");
  set("service_logons", f.serviceLogons ? "1" : "");
  set("hide_agent", f.hideAgentProcesses ? "1" : "");
  set("event_id", normalizeEventIds(f.eventIds));
  return p;
}

/** The severity and the ones above it ("high and above") */
export function severityAndAbove(level: Severity): Severity[] {
  return SEVERITIES.slice(0, SEVERITIES.indexOf(level) + 1) as Severity[];
}

/** A local "YYYY-MM-DDTHH:mm" (datetime-local input) as ISO with offset; empty when invalid */
function localToIso(value: string): string {
  if (!value) return "";
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? "" : d.toISOString();
}

/** The API query of the filters (`fixedNode` replaces the node filter, e.g. on a node page) */
export function apiQuery(f: EventFilters, opts: { cursor?: string | null; limit?: number; fixedNode?: string; now?: Date } = {}): URLSearchParams {
  const p = new URLSearchParams();
  if (f.q.trim()) p.set("q", f.q.trim());
  if (f.sources.length) p.set("source", f.sources.join(","));
  if (f.type) p.set("type", f.type);
  if (f.severities.length) p.set("severity", f.severities.join(","));
  const node = opts.fixedNode ?? f.node.trim();
  if (node) p.set("node", node);
  if (f.range === "custom") {
    const since = localToIso(f.from), until = localToIso(f.to);
    if (since) p.set("since", since);
    if (until) p.set("until", until);
  } else {
    const now = opts.now ?? new Date();
    p.set("since", new Date(now.getTime() - RANGE_MS[f.range]).toISOString());
    p.set("until", now.toISOString());
  }
  if (f.serviceLogons) p.set("service_logons", "true");
  if (f.hideAgentProcesses) p.set("hide_agent_processes", "true");
  const ids = normalizeEventIds(f.eventIds);
  if (ids) p.set("event_id", ids);
  if (opts.cursor) p.set("cursor", opts.cursor);
  p.set("limit", String(opts.limit ?? 50));
  return p;
}

/** Should typing start a search? (Enter always does) */
export function searchReady(text: string): boolean {
  const t = text.trim();
  return t.length === 0 || t.length >= MIN_SEARCH_CHARS;
}

export interface EventRow {
  source: EventSource;
  id: string | number;
  ts: string;
  nodeId: string;
  nodeUuid: string | null;
  hostname: string | null;
  type: string;
  severity: Severity;
  user: string | null;
  eventId: number | null;
  admin?: boolean;
  pairedIds?: (string | number)[];
  details: Record<string, unknown>;
}

export interface EventSearchResult {
  events: EventRow[];
  nextCursor: string | null;
  since: string;
  until: string;
  stopped: boolean;
  stoppedSources: EventSource[];
  message: string | null;
  sources: { source: EventSource; ms: number; rows: number; stopped: boolean }[];
}

/** Old pages and their filters on the Events page */
export function legacySecurityEventsUrl(tab: string | null): string {
  const types: Record<string, string> = { logon: "logon", process: "process", network: "network", registry: "registry", service: "service" };
  if (tab === "file") return "/events?source=file";
  if (tab && types[tab]) return `/events?source=security&type=${types[tab]}`;
  return "/events?source=security";
}
