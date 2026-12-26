/**
 * The query engine's API (/api/v1/query): every answer the page reads, in one place. The names are the server's;
 * tests/api/test_query_engine_saved.py pins them. The server sends its JSON columns (query_dsl, position) as text:
 * the functions here turn them into objects, so the page never sees the text.
 */
import { apiClient, type ApiResponse } from "@/lib/api-client";

// ─── The query itself ────────────────────────────────────────────────

export interface WhereClause { field: string; op: string; value?: unknown }

export interface QueryDSL {
  from: string;
  joins?: { table: string; type?: string }[];
  select?: string[];
  where?: WhereClause[];
  groupBy?: string[];
  orderBy?: { field: string; direction?: string }[];
  limit?: number;
  offset?: number;
}

const list = <T,>(value: unknown): T[] => (Array.isArray(value) ? value as T[] : []);

/** JSON as text or already as an object; an empty object for anything else */
function parsed(value: unknown): Record<string, unknown> {
  let object = value;
  if (typeof value === "string") {
    try { object = JSON.parse(value); } catch { object = null; }
  }
  return object && typeof object === "object" && !Array.isArray(object) ? object as Record<string, unknown> : {};
}

/** A stored query in today's names: older versions saved `join` (one table), `order_by` and `dir` */
export function readQuery(stored: unknown): QueryDSL {
  const q = parsed(stored);
  const joins = list<{ table: string; type?: string }>(q.joins);
  const order = list<{ field: string; direction?: string; dir?: string }>(q.orderBy).length ? q.orderBy : q.order_by;
  return {
    from: typeof q.from === "string" ? q.from : "",
    joins: joins.length || typeof q.join !== "string" || !q.join ? joins : [{ table: q.join }],
    select: list<string>(q.select).filter((c) => c !== "*"),
    where: list<WhereClause>(q.where),
    groupBy: list<string>(q.groupBy),
    orderBy: list<{ field: string; direction?: string; dir?: string }>(order)
      .map((o) => ({ field: o.field, direction: (o.direction ?? o.dir ?? "asc").toLowerCase() })),
    limit: typeof q.limit === "number" ? q.limit : undefined,
    offset: typeof q.offset === "number" ? q.offset : undefined,
  };
}

// ─── Answers ─────────────────────────────────────────────────────────

export interface QueryResult {
  columns: string[];
  rows: Record<string, unknown>[];
  rowCount: number;
  executionMs: number;
  sql?: string;
}

export interface QueryStats {
  totalQueries: number;
  avgRuntimeMs: number;
  queriesToday: number;
  topTables: { table: string; count: number }[];
}

export type RunStatus = "success" | "error" | "timeout" | "cancelled";

export interface HistoryEntry {
  id: string;
  query_dsl: QueryDSL;
  sql_generated: string | null;
  status: RunStatus;
  error_message: string | null;
  runtime_ms: number | null;
  row_count: number | null;
  created_at: string;
}

export interface SavedQuery {
  id: string;
  name: string;
  description: string | null;
  category: string | null;
  tags: string[];
  query_dsl: QueryDSL;
  is_public: boolean;
  /** this user may make it public or private */
  can_share: boolean;
  created_by: string;
  run_count: number;
  avg_runtime_ms: number | null;
  last_run_at: string | null;
}

export interface SavedPage { items: SavedQuery[]; total: number; categories: string[]; tags: string[] }

export interface SavedFields {
  name: string;
  description: string;
  category: string;
  tags: string[];
  is_public: boolean;
  query_dsl: QueryDSL;
}

export type OutputFormat = "json" | "csv" | "email";

export interface ScheduleEntry {
  id: string;
  name: string;
  saved_query_name: string;
  cron_expression: string;
  output_format: OutputFormat;
  enabled: boolean;
  next_run_at: string | null;
  last_run_at: string | null;
  last_status: RunStatus | null;
}

export interface ScheduleResult {
  id: string;
  created_at: string;
  status: RunStatus;
  row_count: number;
  runtime_ms: number;
}

export interface DashboardMeta { id: string; name: string; description: string | null }

export type Visualization = "table" | "number" | "bar" | "list" | "pie" | "line";

/** Where a widget stands: the page sorts by row (y), then column (x) */
export interface WidgetPosition { x: number; y: number; w: number; h: number }

export interface DashboardWidget {
  id: string;
  title: string | null;
  visualization: Visualization;
  position: WidgetPosition;
  /** null: a private query of someone else */
  query_name: string | null;
  query_visible: boolean;
}

export interface Dashboard extends DashboardMeta { widgets: DashboardWidget[] }

// ─── Requests ────────────────────────────────────────────────────────

/** Loads show their error on the page, actions in the client's toast */
const QUIET = { showErrorToast: false };
type Sent<T, K extends keyof T> = Omit<T, K> & Record<K, unknown>;

function mapped<A, B>(answer: ApiResponse<A>, map: (data: A) => B): ApiResponse<B> {
  return { ...answer, data: answer.data === null ? null : map(answer.data) };
}

function search(params: Record<string, string | number | undefined>): string {
  const q = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) if (value !== undefined && value !== "") q.set(key, String(value));
  return q.toString();
}

const put = <T,>(path: string, body: unknown) => apiClient.request<T>(path, {
  method: "PUT", body: JSON.stringify(body), headers: { "Content-Type": "application/json" },
});
const remove = (path: string) => apiClient.request<{ deleted: boolean | number }>(path, { method: "DELETE" });

const savedQuery = (q: Sent<SavedQuery, "query_dsl">): SavedQuery => ({ ...q, tags: q.tags ?? [], query_dsl: readQuery(q.query_dsl) });

const widget = (w: Sent<DashboardWidget, "position">): DashboardWidget => {
  const p = parsed(w.position);
  const number = (key: string, otherwise: number) => (typeof p[key] === "number" ? p[key] as number : otherwise);
  return { ...w, position: { x: number("x", 0), y: number("y", 0), w: number("w", 6), h: number("h", 4) } };
};

/** At most two widgets load at a time: each may keep a database connection busy for seconds */
const WIDGETS_AT_ONCE = 2;
let loading = 0;
const waiting: (() => void)[] = [];
async function inTurn<T>(work: () => Promise<T>): Promise<T> {
  if (loading >= WIDGETS_AT_ONCE) await new Promise<void>((go) => waiting.push(go));
  else loading++;
  try {
    return await work();
  } finally {
    const next = waiting.shift();
    if (next) next(); // takes over this turn
    else loading--;
  }
}

export const queryApi = {
  stats: () => apiClient.richGet<QueryStats>("/query/stats", QUIET),

  history: async (params: { q?: string; status?: string; limit: number; offset: number }) =>
    mapped(await apiClient.richGet<{ items: Sent<HistoryEntry, "query_dsl">[]; total: number }>(`/query/history?${search(params)}`, QUIET),
      (d) => ({ total: d.total, items: d.items.map((h): HistoryEntry => ({ ...h, query_dsl: readQuery(h.query_dsl) })) })),
  clearHistory: () => remove("/query/history"),

  saved: async (params: { q?: string; category?: string; tag?: string; limit: number; offset?: number }) =>
    mapped(await apiClient.richGet<Omit<SavedPage, "items"> & { items: Sent<SavedQuery, "query_dsl">[] }>(`/query/saved?${search(params)}`, QUIET),
      (d): SavedPage => ({ ...d, items: d.items.map(savedQuery) })),
  save: (fields: SavedFields) => apiClient.richPost<{ id: string }>("/query/saved", fields),
  updateSaved: (id: string, fields: Partial<SavedFields>) => put(`/query/saved/${id}`, fields),
  deleteSaved: (id: string) => remove(`/query/saved/${id}`),
  duplicateSaved: (id: string) => apiClient.richPost<{ name: string }>(`/query/saved/${id}/duplicate`, {}),
  runSaved: (id: string) => apiClient.richPost<QueryResult>(`/query/saved/${id}/run`, {}),

  schedules: () => apiClient.richGet<ScheduleEntry[]>("/query/schedules", QUIET),
  createSchedule: (fields: { saved_query_id: string; name: string; cron_expression: string; output_format: OutputFormat }) =>
    apiClient.richPost("/query/schedules", fields),
  enableSchedule: (id: string, enabled: boolean) => put(`/query/schedules/${id}`, { enabled }),
  deleteSchedule: (id: string) => remove(`/query/schedules/${id}`),
  runSchedule: (id: string) =>
    apiClient.richPost<{ rowCount: number; executionMs: number; status: RunStatus; error: string | null }>(`/query/schedules/${id}/run-now`, {}),
  scheduleResults: (id: string) => apiClient.richGet<ScheduleResult[]>(`/query/schedules/${id}/results?limit=5`, QUIET),

  dashboards: () => apiClient.richGet<DashboardMeta[]>("/query/dashboards", QUIET),
  dashboard: async (id: string) =>
    mapped(await apiClient.richGet<DashboardMeta & { widgets: Sent<DashboardWidget, "position">[] }>(`/query/dashboards/${id}`, QUIET),
      (d): Dashboard => ({ ...d, widgets: d.widgets.map(widget).sort((a, b) => a.position.y - b.position.y || a.position.x - b.position.x) })),
  createDashboard: (fields: { name: string; description: string }) => apiClient.richPost<{ id: string }>("/query/dashboards", fields),
  updateDashboard: (id: string, fields: { name: string; description: string }) => put(`/query/dashboards/${id}`, fields),
  deleteDashboard: (id: string) => remove(`/query/dashboards/${id}`),
  addWidget: (dashboard: string, fields: { saved_query_id: string; title: string; visualization: Visualization; position: WidgetPosition }) =>
    apiClient.richPost(`/query/dashboards/${dashboard}/widgets`, fields),
  updateWidget: (dashboard: string, id: string, fields: { title: string; visualization: Visualization }) =>
    put(`/query/dashboards/${dashboard}/widgets/${id}`, fields),
  deleteWidget: (dashboard: string, id: string) => remove(`/query/dashboards/${dashboard}/widgets/${id}`),
  /** null when the widget is gone from the page before its turn */
  widgetData: (dashboard: string, id: string, wanted: () => boolean) => inTurn(async () =>
    (wanted() ? apiClient.richGet<QueryResult>(`/query/dashboards/${dashboard}/widgets/${id}/data`, QUIET) : null)),
};
