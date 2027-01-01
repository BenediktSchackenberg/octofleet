"use client";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { useAuth } from "@/lib/auth-context";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { PushJobsBlock } from "@/components/discovery/push-jobs-block";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDateTime } from "@/lib/format";
import { TASK_WINDOW_HOURS } from "@/lib/tasks";
import { JobStateText, JobTarget, firstLine, useJobTypeLabel } from "@/components/job-ui";
import { CreateJobDialog } from "@/components/create-job-dialog";
import { CLUSTER_WAIT_REASON, ClusterInstallWaitLine, type ClusterInstallWait } from "@/components/cluster-install-wait";
import { WaitsBehindLine, type WaitsBehind } from "@/components/job-waits-behind";
import { SearchInput } from "@/components/ui/search-input";

/** The Jobs list (docs/UI-STYLE.md): the states as tabs with their counts, one filter row, the shared
 *  table. A row opens the job's page. With ?node= each job's state is that node's own run of it. */

interface JobSummary {
  total: number;
  pending: number;
  queued: number;
  running: number;
  success: number;
  failed: number;
  cancelled: number;
  /** pending runs that wait for a cluster node's maintenance window */
  waiting: number;
  /** runs that wait behind another job of their node (the agent runs one job at a time) */
  behind: number;
  /** cluster run checks answered while their node still restarted */
  restarting: number;
}

interface NodeResult {
  status: string;
  exit_code: number | null;
  finished_at: string | null;
  error: string | null;
  /** a cluster run's check answered while the node still restarted */
  node_restarting?: boolean;
  /** cluster_maintenance_window while the run waits for the cluster node's window */
  waiting_reason?: string | null;
  waiting_detail?: ClusterInstallWait | null;
  /** not started: the job this node's agent runs now */
  waits_behind?: WaitsBehind | null;
}

interface Job {
  id: string;
  name: string;
  commandType: string;
  targetType: string;
  targetName?: string;
  createdAt: string;
  summary: JobSummary;
  nodeResult?: NodeResult;
}

type Counts = Record<"total" | "running" | "pending" | "success" | "failed" | "cancelled", number>;

/** The state tabs, in this order; "" is all jobs */
const STATUSES = ["running", "pending", "failed", "success", "cancelled"] as const;
/** Time ranges of the filter; the default is the window of the Tasks page and the sidebar badge */
const RANGES = { "24h": 24, "7d": TASK_WINDOW_HOURS, "30d": 30 * 24, all: 0 } as const;
type Range = keyof typeof RANGES;
const DEFAULT_RANGE: Range = "7d";
const PAGE_SIZE = 50;

interface Filters { q: string; status: string; type: string; range: Range; node: string }
const EMPTY_FILTERS: Filters = { q: "", status: "", type: "", range: DEFAULT_RANGE, node: "" };

/** Filters from the URL (?q=&status=&type=&range=&node=); unknown values are ignored */
function filtersFromUrl(): Filters {
  const p = new URLSearchParams(window.location.search);
  const range = p.get("range") as Range | null;
  const status = p.get("status") || "";
  return {
    q: p.get("q") || "",
    status: (STATUSES as readonly string[]).includes(status) ? status : "",
    type: p.get("type") || "",
    range: range && range in RANGES ? range : DEFAULT_RANGE,
    node: p.get("node") || "",
  };
}

/** Keeps the filters in the URL (replaceState: no history entry per change) */
function filtersToUrl(f: Filters) {
  const url = new URL(window.location.href);
  for (const key of ["q", "status", "type", "range", "node", "target"]) url.searchParams.delete(key);
  if (f.q) url.searchParams.set("q", f.q);
  if (f.status) url.searchParams.set("status", f.status);
  if (f.type) url.searchParams.set("type", f.type);
  if (f.range !== DEFAULT_RANGE) url.searchParams.set("range", f.range);
  if (f.node) url.searchParams.set("node", f.node);
  window.history.replaceState(null, "", url.toString());
}

/** The job's state from its runs across the fleet */
function jobState(s: JobSummary): string {
  if (s.running + s.queued > 0) return "running";
  if (s.pending > 0) return "pending";
  if (s.failed > 0) return "failed";
  if (s.total > 0 && s.success === s.total) return "success";
  if (s.restarting > 0) return "restarting";
  if (s.cancelled > 0) return "cancelled";
  return "pending";
}

/** The fleet's result of a job: "12 of 12" and, when some failed, how many */
function FleetResult({ summary }: { summary: JobSummary }) {
  const { t } = useI18n();
  return (
    <span className="whitespace-nowrap">
      {t("jobsPage.result.succeeded", { success: summary.success, total: summary.total })}
      {summary.failed > 0 && <span className="text-red-500"> · {t("jobsPage.result.failed", { count: summary.failed })}</span>}
      {summary.waiting > 0 && (
        <span className="text-amber-700 dark:text-amber-400" title={t("clusterWindow.countHint")}
          data-testid="job-waiting-count"> · {t("clusterWindow.jobWaiting", { count: summary.waiting })}</span>
      )}
      {summary.behind > 0 && (
        <span className="text-amber-700 dark:text-amber-400" title={t("jobQueue.hint")}
          data-testid="job-behind-count"> · {t("jobQueue.behindCount", { count: summary.behind })}</span>
      )}
    </span>
  );
}

/** This node's result of a job: exit code and finish time, or why it failed */
function NodeRunResult({ result, node }: { result: NodeResult; node: string | null }) {
  const { t } = useI18n();
  if (result.status === "pending" && result.waiting_reason === CLUSTER_WAIT_REASON && result.waiting_detail) {
    return <ClusterInstallWaitLine detail={result.waiting_detail} compact />;
  }
  if (result.waits_behind) return <WaitsBehindLine behind={result.waits_behind} node={node} compact />;
  if (result.status === "failed" && result.error) {
    return <span className="block truncate text-red-500" title={result.error}>{firstLine(result.error)}</span>;
  }
  if (result.exit_code === null && !result.finished_at) return <span className="text-muted-foreground">-</span>;
  return (
    <span className="whitespace-nowrap text-muted-foreground">
      {result.exit_code !== null && t("jobsPage.result.exitCode", { code: result.exit_code })}
      {result.exit_code !== null && result.finished_at && " · "}
      {result.finished_at && formatDateTime(result.finished_at)}
    </span>
  );
}

const field = "h-8 rounded-md border border-input bg-background px-2 text-sm";

export default function JobsPage() {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const canCreate = hasPermission("jobs:create");
  const router = useRouter();
  const typeLabel = useJobTypeLabel();
  const [jobs, setJobs] = useState<Job[]>([]);
  const [total, setTotal] = useState(0);
  const [counts, setCounts] = useState<Counts | null>(null);
  const [commandTypes, setCommandTypes] = useState<string[]>([]);
  const [nodeName, setNodeName] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [showCreate, setShowCreate] = useState(false);
  // Filters are read from the URL after mounting (like useTabParam); null = not read yet
  const [filters, setFilters] = useState<Filters | null>(null);
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  // ?target=<node> ("Run a job" on the node page): open the dialog with that node
  const [initialNode, setInitialNode] = useState<string | undefined>(undefined);

  useEffect(() => {
    const f = filtersFromUrl();
    setFilters(f);
    setSearch(f.q);
    const target = new URLSearchParams(window.location.search).get("target");
    if (target) { setInitialNode(target); setShowCreate(true); }
  }, []);

  const update = (change: Partial<Filters>) => {
    setFilters((current) => {
      const next = { ...(current ?? EMPTY_FILTERS), ...change };
      filtersToUrl(next);
      return next;
    });
    setOffset(0);
  };

  // Search: applied 300 ms after the last keystroke
  const searchTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const onSearch = (value: string) => {
    setSearch(value);
    if (searchTimer.current) clearTimeout(searchTimer.current);
    searchTimer.current = setTimeout(() => update({ q: value.trim() }), 300);
  };

  const fetchJobs = useCallback(async () => {
    if (!filters) return;
    try {
      const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
      if (filters.node) params.set("node", filters.node);
      if (filters.status) params.set("status", filters.status);
      if (filters.type) params.set("command_type", filters.type);
      if (filters.q) params.set("q", filters.q);
      if (RANGES[filters.range]) params.set("since_hours", String(RANGES[filters.range]));
      const data = await apiClient.get<{ jobs: any[]; total: number; counts: Counts; command_types: string[];
        node?: { hostname?: string } }>(`/jobs?${params.toString()}`, { showErrorToast: false });
      setJobs((data?.jobs || []).map((j: any) => ({
        id: j.job_id || j.id,
        name: j.name,
        commandType: j.command_type || j.commandType,
        targetType: j.target_type || j.targetType,
        targetName: j.target_name || j.targetName,
        createdAt: j.created_at || j.createdAt,
        summary: {
          total: j.total_instances ?? 0,
          pending: j.pending ?? 0,
          queued: j.queued ?? 0,
          running: j.running ?? 0,
          success: j.success ?? 0,
          failed: j.failed ?? 0,
          cancelled: j.cancelled ?? 0,
          waiting: j.waiting ?? 0,
          behind: j.behind ?? 0,
          restarting: j.restarting ?? 0,
        },
        nodeResult: j.node_result ?? undefined,
      })));
      setTotal(data?.total ?? 0);
      setCounts(data?.counts ?? null);
      setCommandTypes(data?.command_types ?? []);
      setNodeName(data?.node?.hostname ?? null);
    } catch (err) {
      console.error("Failed to fetch jobs:", err);
    } finally {
      setLoading(false);
    }
  }, [filters, offset]);

  useEffect(() => {
    if (!filters) return;
    fetchJobs();
    const interval = setInterval(fetchJobs, 5000);
    return () => clearInterval(interval);
  }, [filters, fetchJobs]);

  const f = filters ?? EMPTY_FILTERS;
  const filtered = !!(f.q || f.status || f.type || f.range !== DEFAULT_RANGE);
  const forNode = !!f.node;
  const nodeLabel = nodeName || f.node;
  const count = (key: keyof Counts) => counts?.[key] ?? 0;

  return (
    <div className="min-h-screen bg-background p-6">
      <div className="max-w-7xl">
        {/* Header: title and one line saying what the list shows; one action */}
        <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3 mb-4">
          <div className="min-w-0">
            {forNode ? (
              <>
                <h1 className="text-2xl font-semibold wrap-break-word">
                  {t("jobsPage.forNodeTitle")}{" "}
                  <Link href={`/nodes/${encodeURIComponent(f.node)}`} className="hover:underline">{nodeLabel}</Link>
                </h1>
                <p className="mt-1 text-sm text-muted-foreground">
                  {t("jobsPage.forNodeHint")}{" "}
                  <button type="button" className="underline hover:text-foreground" onClick={() => update({ node: "" })}>
                    {t("jobsPage.showAllJobs")}
                  </button>
                </p>
              </>
            ) : (
              <>
                <h1 className="text-2xl font-semibold">{t("jobsPage.title")}</h1>
                <p className="mt-1 text-sm text-muted-foreground">{t("jobsPage.description")}</p>
              </>
            )}
          </div>
          {canCreate && (
            <Button size="sm" onClick={() => setShowCreate(true)}>
              <Plus aria-hidden="true" />{t("jobsPage.newJob")}
            </Button>
          )}
        </div>

        {/* The states as tabs: each count once, in its tab. Failed is red when there is one. */}
        <Tabs value={f.status || "all"} onValueChange={(value) => update({ status: value === "all" ? "" : value })}>
          <TabsList variant="line" aria-label={t("jobsPage.filters.status")} title={t("jobsPage.countsNote")}
            className="flex w-full flex-wrap justify-start gap-x-1 gap-y-0 border-b p-0 group-data-[orientation=horizontal]/tabs:h-auto [&>[data-slot=tabs-trigger]]:flex-none">
            <TabsTrigger value="all">{t("jobsPage.tabs.all")} <span className="text-muted-foreground">{count("total")}</span></TabsTrigger>
            {STATUSES.map((s) => (
              <TabsTrigger key={s} value={s} className={s === "failed" && count("failed") > 0 ? "text-red-500 dark:text-red-500" : ""}>
                {t(`jobsPage.status.${s}`)} <span className={s === "failed" && count("failed") > 0 ? "" : "text-muted-foreground"}>{count(s)}</span>
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        {/* Filters - kept in the URL */}
        <div className="mt-4 mb-3 flex flex-wrap items-center gap-2">
          <SearchInput value={search} onChange={onSearch} label={t("jobsPage.filters.search")} className="w-64" testId="jobs-search" />
          <select value={f.type} onChange={(e) => update({ type: e.target.value })} className={field} aria-label={t("jobsPage.filters.type")}>
            <option value="">{t("jobsPage.filters.allTypes")}</option>
            {commandTypes.map((type) => (<option key={type} value={type}>{typeLabel(type)}</option>))}
          </select>
          <select value={f.range} onChange={(e) => update({ range: e.target.value as Range })} className={field} aria-label={t("jobsPage.filters.range")}>
            {(Object.keys(RANGES) as Range[]).map((r) => (<option key={r} value={r}>{t(`jobsPage.range.${r}`)}</option>))}
          </select>
          {filtered && (
            <button type="button" onClick={() => { setSearch(""); update({ ...EMPTY_FILTERS, node: f.node }); }}
              className="text-sm text-muted-foreground underline hover:text-foreground">
              {t("jobsPage.resetFilters")}
            </button>
          )}
        </div>

        {loading ? (
          <p className="py-6 text-sm text-muted-foreground">{t("jobsPage.loading")}</p>
        ) : jobs.length === 0 ? (
          // Empty is one line
          <p className="border-t py-3 text-sm text-muted-foreground">
            {filtered || forNode ? t("jobsPage.noMatches") : t("jobsPage.empty")}{" "}
            {!filtered && !forNode && canCreate && (
              <button type="button" className="underline hover:text-foreground" onClick={() => setShowCreate(true)}>{t("jobsPage.newJob")}</button>
            )}
          </p>
        ) : (
          <>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-36">{forNode ? t("jobsPage.columns.stateOnNode") : t("jobsPage.columns.status")}</TableHead>
                  <TableHead>{t("jobsPage.columns.job")}</TableHead>
                  <TableHead>{t("jobsPage.columns.target")}</TableHead>
                  <TableHead>{forNode ? t("jobsPage.columns.resultOnNode") : t("jobsPage.columns.result")}</TableHead>
                  <TableHead className="w-44">{t("jobsPage.columns.created")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {jobs.map((job) => (
                  <TableRow key={job.id} className="cursor-pointer" onClick={() => router.push(`/jobs/${job.id}`)}>
                    <TableCell><JobStateText state={job.nodeResult ? (job.nodeResult.node_restarting ? "restarting" : job.nodeResult.status) : jobState(job.summary)} /></TableCell>
                    <TableCell className="max-w-[420px]">
                      <Link href={`/jobs/${job.id}`} className="block truncate font-medium hover:underline" title={job.name}
                        onClick={(e) => e.stopPropagation()}>{job.name}</Link>
                      {/* the type, unless the name already says it ('Install updates: libsqlite3-0') */}
                      {!job.name.toLowerCase().startsWith(typeLabel(job.commandType).toLowerCase()) && (
                        <div className="truncate text-xs text-muted-foreground">{typeLabel(job.commandType)}</div>
                      )}
                    </TableCell>
                    <TableCell className="max-w-[220px]"><JobTarget type={job.targetType} name={job.targetName} /></TableCell>
                    <TableCell className="max-w-[360px]">
                      {job.nodeResult ? <NodeRunResult result={job.nodeResult} node={nodeLabel} /> : <FleetResult summary={job.summary} />}
                    </TableCell>
                    <TableCell className="whitespace-nowrap text-muted-foreground">{formatDateTime(job.createdAt)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            {/* Paging */}
            <div className="mt-3 flex items-center justify-between text-sm text-muted-foreground">
              <span>{t("jobsPage.paging.range", { from: offset + 1, to: offset + jobs.length, total })}</span>
              {total > PAGE_SIZE && (
                <div className="flex gap-2">
                  <Button variant="outline" size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>
                    <ChevronLeft aria-hidden="true" />{t("jobsPage.paging.previous")}
                  </Button>
                  <Button variant="outline" size="sm" disabled={offset + jobs.length >= total} onClick={() => setOffset(offset + PAGE_SIZE)}>
                    {t("jobsPage.paging.next")}<ChevronRight aria-hidden="true" />
                  </Button>
                </div>
              )}
            </div>
          </>
        )}

        {/* Agent installations (client push from Fleet -> Discovered) are jobs too: listed here with their state.
            They target a device without an agent, not a node, so they are not in the job counts above. */}
        {!forNode && hasPermission("nodes:read") && (
          <div className="mt-10">
            <PushJobsBlock title={t("discovered.installationsTitle")} testId="jobs-push-jobs" />
          </div>
        )}
      </div>

      {showCreate && (
        <CreateJobDialog
          initialNode={initialNode}
          onClose={() => { setShowCreate(false); setInitialNode(undefined); }}
          onCreated={(id) => router.push(`/jobs/${id}`)}
        />
      )}
    </div>
  );
}
