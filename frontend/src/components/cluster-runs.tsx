"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { AlertTriangle, FlaskConical, Link2, ListOrdered, PlayCircle, X } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { useLiveReload } from "@/hooks/useLiveReload";
import { Section, StateText } from "@/components/ui/facts";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { acceptKey, fitTone, isActive, outcomeTone, type ClusterRunSummary, type NodeCapacity, type PlannedNode, type Refusal,
  type RelatedCluster, type RunAccept, type RunPlan } from "@/lib/cluster-runs";
import { capacityText, fieldText, stopActionText, type RunTextLocale } from "@/lib/run-text";

type T = (k: string, p?: Record<string, string | number>) => string;
/** the newest runs on the cluster page; all of them on /clusters/<id>/runs */
const SECTION_RUNS = 5;

/** "Pretend run · finished · would stop" - the run's mode, state and outcome in words */
export function runStateText(t: T, run: { mode: string; state: string; outcome: string | null }): string {
  const parts = [t(`clusterRuns.mode.${run.mode}`), t(`clusterRuns.state.${run.state}`)];
  if (run.outcome && run.outcome !== run.state) parts.push(t(`clusterRuns.outcome.${run.outcome}`));
  return parts.join(" · ");
}

/** A refusal in the reader's language (the server's English message as its hover text); a value the server wrote
 *  (a capacity) comes with its code in r.t */
export function refusalText(t: T, lang: RunTextLocale, r: Refusal): string {
  const values: Record<string, string | number> = {};
  for (const [k, v] of Object.entries(r)) if (typeof v === "string" || typeof v === "number") values[k] = v;
  for (const field of Object.keys(r.t ?? {})) if (typeof r[field] === "string") values[field] = fieldText(lang, r, field);
  if (Array.isArray(r.roles)) values.roles = (r.roles as string[]).join(", ");
  const key = `clusterRuns.refusal.${r.code}`;
  const text = t(key, values);
  return text === key ? r.message : text;
}

/** C6-2: a guest cluster's nodes "move live" only when the node hosting them is drained; else "not moved" (named) */
export function relatedText(t: T, r: RelatedCluster): string {
  const nodes = (r.nodes ?? []).join(", ") || "-";
  if (r.relation !== "guest" || r.moving === undefined) return t(`clusterRuns.related.${r.relation}`, { nodes });
  const staying = r.staying ?? [];
  if (r.moving.length === 0) {
    const hosts = [...new Set(staying.map((n) => r.hosts?.[n] ?? "-"))].sort((a, b) => a.localeCompare(b)).join(", ");
    return t("clusterRuns.related.guestNotMoved", { nodes, hosts });
  }
  if (staying.length === 0) return t("clusterRuns.related.guest", { nodes });
  return t("clusterRuns.related.guestSome", { nodes, moving: r.moving.join(", "), staying: staying.join(", ") });
}

/** The clusters that run on this one or this one on them: a guest cluster's nodes move live while its host is drained */
export function RelatedClusters({ t, related }: { t: T; related: RelatedCluster[] | undefined }) {
  if (!related || related.length === 0) return null;
  return (
    <ul className="space-y-1 text-sm" data-testid="cluster-run-related">
      {related.map((r) => (
        <li key={`${r.relation}-${r.clusterId}`} className="flex items-start gap-1.5">
          <Link2 className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <span>
            <Link href={`/clusters/${r.clusterId}`} className="font-medium hover:underline">{r.name ?? "-"}</Link>
            {": "}{relatedText(t, r)}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** The cluster page's "Cluster runs" section: the newest runs, and a pretend run - the plan (order and why) and what
 *  stands in the way are shown before it starts. Nothing changes on the cluster in a pretend run. */
export function ClusterRunsSection({ clusterId }: { clusterId: string }) {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const router = useRouter();
  const reload = useLiveReload();
  const canRun = hasPermission("clusters:run");
  const canOrder = hasPermission("settings:write");
  const [runs, setRuns] = useState<ClusterRunSummary[] | null>(null);
  const [total, setTotal] = useState(0);
  const [plan, setPlan] = useState<RunPlan | null>(null);
  const [planOpen, setPlanOpen] = useState(false);
  const [starting, setStarting] = useState(false);
  // the admin's OK for VMs that are no cluster role and roles that need one: sent with the start, kept with the run
  const [accept, setAccept] = useState<RunAccept>({ vms: [], roles: [] });

  useEffect(() => {
    let cancelled = false;
    apiClient.request<{ runs: ClusterRunSummary[]; total: number }>(`/clusters/${clusterId}/runs?limit=${SECTION_RUNS}`, { showErrorToast: false }).then((res) => {
      if (cancelled) return;
      setRuns(res.ok && res.data ? res.data.runs : []);
      setTotal(res.ok && res.data ? res.data.total : 0);
    });
    return () => { cancelled = true; };
  }, [clusterId, reload]);

  const loadPlan = useCallback(async () => {
    const res = await apiClient.request<RunPlan>(`/clusters/${clusterId}/run-plan?mode=pretend`);
    if (res.ok && res.data) setPlan(res.data);
  }, [clusterId]);

  const open = async () => {
    setPlanOpen(true);
    await loadPlan();
  };

  const start = async () => {
    setStarting(true);
    const res = await apiClient.request<{ id: string }>(`/clusters/${clusterId}/runs`, {
      method: "POST", body: JSON.stringify({ mode: "pretend", accept }), headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    setStarting(false);
    if (res.ok && res.data) {
      toast.success(t("clusterRuns.startedToast"));
      router.push(`/clusters/${clusterId}/runs/${res.data.id}`);
    } else {
      toast.error(t("clusterRuns.startFailed"), { description: res.error ?? undefined });
      await loadPlan();
    }
  };

  const active = runs?.find((r) => isActive(r.state));
  return (
    <Section title={t("clusterRuns.title")} icon={FlaskConical} testId="cluster-runs"
      action={canRun && !planOpen
        ? <Button size="sm" variant="outline" onClick={open} disabled={!!active} data-testid="cluster-run-pretend">
            <FlaskConical aria-hidden="true" />{t("clusterRuns.pretendRun")}
          </Button>
        : undefined}>
      <p className="mb-3 text-sm text-muted-foreground">{t("clusterRuns.intro")}</p>
      {planOpen && <PlanPanel t={t} plan={plan} starting={starting} onStart={start} onClose={() => setPlanOpen(false)}
        accept={accept} onAccept={setAccept} canOrder={canOrder} clusterId={clusterId} onReload={loadPlan} />}
      {runs === null ? <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
        : runs.length === 0 ? <p className="text-sm text-muted-foreground" data-testid="cluster-runs-none">{t("clusterRuns.none")}</p>
        : <RunsTable t={t} clusterId={clusterId} runs={runs} />}
      {total > SECTION_RUNS && (
        <Link href={`/clusters/${clusterId}/runs`} className="mt-2 inline-block text-sm text-primary hover:underline" data-testid="cluster-runs-all">
          {t("clusterRuns.allRuns", { count: total })}
        </Link>
      )}
    </Section>
  );
}

/** The runs of a cluster, newest first: when, kind and state, who, the result */
export function RunsTable({ t, clusterId, runs }: { t: T; clusterId: string; runs: ClusterRunSummary[] }) {
  return (
    <Table data-testid="cluster-runs-table">
      <TableHeader><TableRow>
        <TableHead>{t("clusterRuns.started")}</TableHead>
        <TableHead>{t("clusterRuns.run")}</TableHead>
        <TableHead>{t("clusterRuns.by")}</TableHead>
        <TableHead>{t("clusterRuns.result")}</TableHead>
      </TableRow></TableHeader>
      <TableBody>
        {runs.map((r) => (
          <TableRow key={r.id}>
            <TableCell className="whitespace-nowrap"><Link href={`/clusters/${clusterId}/runs/${r.id}`} className="hover:underline">{formatDateTime(r.startedAt)}</Link></TableCell>
            <TableCell>{runStateText(t, r)}</TableCell>
            <TableCell className="text-muted-foreground">{r.startedBy}</TableCell>
            <TableCell className="max-w-xl truncate" title={r.reason ?? undefined}>
              <StateText tone={outcomeTone(r.outcome ?? r.state)}>{r.reason ?? "-"}</StateText>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/** What a run does with a node: install N updates, restart only, not touched, or unknown */
export function touchText(t: T, n: PlannedNode): string {
  if (n.touch === "install") return t("clusterRuns.touch.install", { count: n.updates?.length ?? 0 });
  return n.touch ? t(`clusterRuns.touch.${n.touch}`) : "-";
}

// the plan's table: every cell wraps (long names too) and starts at the top
const PLAN_HEAD = "whitespace-normal align-bottom";
const PLAN_CELL = "whitespace-normal align-top [overflow-wrap:anywhere]";

const gb = (mb: number) => `${(mb / 1024).toFixed(1)} GB`;

/** The capacity of a node: the line (fits on the others, what each keeps free), a click shows where each VM would go */
function CapacityCell({ t, lang, name, fit }: { t: T; lang: RunTextLocale; name: string; fit: NodeCapacity | undefined }) {
  if (!fit) return <>-</>;
  const node = fit.t?.value;
  const text = capacityText(lang, name, fit.value, Array.isArray(node) ? null : node);
  if (!fit.moves || fit.moves.length === 0) return <StateText tone={fitTone(fit.ok)}>{text}</StateText>;
  return (
    <details>
      <summary className="cursor-pointer"><StateText tone={fitTone(fit.ok)}>{text}</StateText></summary>
      <ul className="mt-1 space-y-0.5 text-muted-foreground" data-testid="cluster-run-placement">
        {fit.moves.map((m) => (
          <li key={m.vm}>{t("clusterRuns.moveTo", { vm: m.vm, size: gb(m.mb), node: m.to ?? "-" })}</li>
        ))}
      </ul>
    </details>
  );
}

/** The plan of a pretend run before it starts: the order with the reason per node, what it does with each, the capacity
 *  (with Hyper-V) or the role types, the VMs that go down with a restart and the roles that need an OK, what stands in the
 *  way, Start */
function PlanPanel({ t, plan, starting, onStart, onClose, accept, onAccept, canOrder, clusterId, onReload }: {
  t: T; plan: RunPlan | null; starting: boolean; onStart: () => void; onClose: () => void;
  accept: RunAccept; onAccept: (a: RunAccept) => void; canOrder: boolean; clusterId: string; onReload: () => Promise<void>;
}) {
  const { locale } = useI18n();
  const needsOk = (plan?.roleTypes ?? []).filter((k) => k.needsOk);
  // a VM without a role needs the OK only where its node may restart; on a node known not to restart it is information
  const askVms = (plan?.localVms ?? []).filter((v) => v.affected !== false);
  const infoVms = (plan?.localVms ?? []).filter((v) => v.affected === false);
  const toggle = (list: "vms" | "roles", key: string, on: boolean) =>
    onAccept({ ...accept, [list]: on ? [...accept[list].filter((k) => k !== key), key] : accept[list].filter((k) => k !== key) });
  return (
    <div className="mb-6 space-y-3 border-l-2 border-foreground/25 pl-4" data-testid="cluster-run-plan">
      <div className="flex items-center justify-between gap-2">
        <h3 className="flex items-center gap-1.5 text-sm font-semibold"><ListOrdered className="size-4" aria-hidden="true" />{t("clusterRuns.planTitle")}</h3>
        <Button size="sm" variant="ghost" onClick={onClose} aria-label={t("common.close")}><X aria-hidden="true" /></Button>
      </div>
      <p className="text-sm text-muted-foreground">{t("clusterRuns.planPretend")}</p>
      {!plan ? <p className="text-sm text-muted-foreground">{t("common.loading")}</p> : (
        <>
          {plan.inventoryAt && <p className="text-xs text-muted-foreground">{t("clusterRuns.planAsOf", { time: formatDateTime(plan.inventoryAt) })}</p>}
          {plan.order.length > 0 && (
            // fixed columns that wrap and start at the top: nothing is cut or scrolls sideways at 1280 px (C5-1)
            <Table data-testid="cluster-run-order" className="table-fixed">
              <colgroup>
                <col className="w-10" /><col className="w-[18%]" /><col className="w-[30%]" /><col className="w-[20%]" /><col />
              </colgroup>
              <TableHeader><TableRow>
                <TableHead className={PLAN_HEAD}>#</TableHead>
                <TableHead className={PLAN_HEAD}>{t("clusters.node")}</TableHead>
                <TableHead className={PLAN_HEAD}>{t("clusterRuns.why")}</TableHead>
                <TableHead className={PLAN_HEAD}>{t("clusterRuns.does")}</TableHead>
                <TableHead className={PLAN_HEAD}>{plan.hyperV ? t("clusterRuns.capacity") : t("clusterRuns.roleTypes")}</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {plan.order.map((n) => (
                  <TableRow key={n.name} className="hover:bg-transparent">
                    <TableCell className={PLAN_CELL}>{n.position}</TableCell>
                    <TableCell className={PLAN_CELL}>{n.nodeId ? <Link href={`/nodes/${n.nodeId}`} className="hover:underline">{n.name}</Link> : n.name}</TableCell>
                    <TableCell className={`${PLAN_CELL} text-muted-foreground`}>{fieldText(locale, n, "reason")}</TableCell>
                    <TableCell className={`${PLAN_CELL} text-xs`} data-testid="cluster-run-touch">
                      <StateText tone={n.touch === "unknown" ? "warn" : undefined}>{touchText(t, n)}</StateText>
                      {n.touch === "untouched" && n.restarts === true && (
                        <span className="block"><StateText tone="warn">{t(plan.hyperVState === "no" ? "clusterRuns.touchNotFreshNoHyperV" : "clusterRuns.touchNotFresh")}</StateText></span>
                      )}
                      {n.build && <span className="block text-muted-foreground">{t("clusterRuns.build", { build: n.build })}</span>}
                    </TableCell>
                    <TableCell className={`${PLAN_CELL} text-xs`} data-testid={plan.hyperV ? "cluster-run-capacity" : "cluster-run-kinds"}>
                      {/* a node known not to be touched is not drained: nothing has to fit on the others (its role types stay) */}
                      {plan.hyperV
                        ? n.touch === "untouched" && n.restarts === false
                          ? <span className="text-muted-foreground">{t("clusterRuns.notDrained")}</span>
                          : <CapacityCell t={t} lang={locale} name={n.name} fit={plan.capacity?.find((c) => c.node === n.name)} />
                        : (n.kinds ?? []).map((k) => `${fieldText(locale, k, "label")} ${k.count}`).join(", ") || "-"}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
          {plan.nothingToDo && <p className="text-sm" role="status" data-testid="cluster-run-nothing">{t("clusterRuns.nothingToDo")}</p>}
          <FixedOrder t={t} plan={plan} canOrder={canOrder} clusterId={clusterId} onReload={onReload} />
          {(plan.roleTypes ?? []).length > 0 && (
            <details data-testid="cluster-run-role-types">
              <summary className="cursor-pointer text-sm font-medium">{t("clusterRuns.roleTypesTitle")}</summary>
              <ul className="mt-1 space-y-0.5 text-xs">
                {(plan.roleTypes ?? []).map((k) => (
                  <li key={k.label}><span className="font-medium">{fieldText(locale, k, "label")} ({k.count})</span>: {fieldText(locale, k, "how")}</li>
                ))}
              </ul>
            </details>
          )}
          {(askVms.length > 0 || needsOk.length > 0) && (
            <div className="space-y-1 text-sm" data-testid="cluster-run-accept">
              <p className="font-medium">{t("clusterRuns.acceptTitle")}</p>
              <p className="text-xs text-muted-foreground">{t("clusterRuns.acceptHint")}</p>
              {askVms.map((v) => {
                const key = acceptKey(v.node, v.vm);
                return (
                  <label key={key} className="flex items-start gap-2">
                    <input type="checkbox" className="mt-1" checked={accept.vms.includes(key)} onChange={(e) => toggle("vms", key, e.target.checked)} />
                    <span>{t("clusterRuns.localVm", { vm: v.vm, node: v.node, action: stopActionText(locale, v.stopActionName) })}</span>
                  </label>
                );
              })}
              {plan?.roleOks ? plan.roleOks.map((r) => (
                // Q2: always asked; per role what this run can do to it (drained with its node, moved by the last step, none)
                <label key={r.accept} className="flex items-start gap-2" data-testid="cluster-run-role-ok">
                  <input type="checkbox" className="mt-1" checked={accept.roles.includes(r.accept)} onChange={(e) => toggle("roles", r.accept, e.target.checked)} />
                  <span>{t("clusterRuns.roleNeedsOk", { role: r.role, kind: fieldText(locale, r, "kind"), how: fieldText(locale, r, "how") })}{" "}
                    <span className="text-muted-foreground">{t(`clusterRuns.roleFate.${r.fate}`, { owner: r.owner, first: r.first ?? "-" })}</span></span>
                </label>
              )) : needsOk.flatMap((k) => k.roles.map((r) => {
                const key = r.trim().toLowerCase();
                return (
                  <label key={key} className="flex items-start gap-2">
                    <input type="checkbox" className="mt-1" checked={accept.roles.includes(key)} onChange={(e) => toggle("roles", key, e.target.checked)} />
                    <span>{t("clusterRuns.roleNeedsOk", { role: r, kind: fieldText(locale, k, "label"), how: fieldText(locale, k, "how") })}</span>
                  </label>
                );
              }))}
            </div>
          )}
          {infoVms.length > 0 && (
            <div className="space-y-1 text-sm" data-testid="cluster-run-not-affected">
              <p className="font-medium">{t("clusterRuns.notAffectedTitle")}</p>
              <ul className="space-y-0.5 text-xs text-muted-foreground">
                {infoVms.map((v) => <li key={acceptKey(v.node, v.vm)}>{t("clusterRuns.localVmNotAffected", { vm: v.vm, node: v.node })}</li>)}
              </ul>
            </div>
          )}
          <RelatedClusters t={t} related={plan.related} />
          {plan.refusals.length > 0 && (
            <ul className="space-y-1 text-sm text-amber-700 dark:text-amber-400" role="status" data-testid="cluster-run-refusals">
              {plan.refusals.map((r, i) => (
                <li key={`${r.code}-${i}`} className="flex items-start gap-1.5" title={r.message}>
                  <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />{refusalText(t, locale, r)}
                  {r.code === "run_active" && r.runId && plan.activeRun && (
                    <Link href={`/clusters/${plan.clusterId}/runs/${r.runId}`} className="ml-1 underline">{t("clusterRuns.openRun")}</Link>
                  )}
                </li>
              ))}
            </ul>
          )}
          <p className="text-xs text-muted-foreground">
            {t("clusterRuns.planSettings", { minutes: plan.settings.nodeMinutes, seconds: plan.settings.maintenanceWaitSeconds, wait: plan.settings.healthWaitMinutes })}
          </p>
          <div className="flex gap-2">
            <Button size="sm" onClick={onStart} disabled={!plan.canStart || starting} data-testid="cluster-run-start">
              <PlayCircle aria-hidden="true" />{starting ? t("common.loading") : t("clusterRuns.startPretend")}
            </Button>
            <Button size="sm" variant="outline" onClick={onClose}>{t("common.cancel")}</Button>
          </div>
        </>
      )}
    </div>
  );
}

/** The cluster's fixed node order (wins over the rule): shown, and set or cleared by an admin (settings:write) */
function FixedOrder({ t, plan, canOrder, clusterId, onReload }: {
  t: T; plan: RunPlan; canOrder: boolean; clusterId: string; onReload: () => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState("");
  const [saving, setSaving] = useState(false);
  const save = async (order: string[] | null) => {
    setSaving(true);
    const res = await apiClient.request(`/clusters/${clusterId}/run-order`, {
      method: "PUT", body: JSON.stringify({ order }), headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    setSaving(false);
    if (res.ok) {
      toast.success(t("clusterRuns.fixedOrderSaved"));
      setEditing(false);
      await onReload();
    } else {
      toast.error(t("clusterRuns.fixedOrderFailed"), { description: res.error ?? undefined });
    }
  };
  return (
    <div className="space-y-1 text-xs text-muted-foreground" data-testid="cluster-run-fixed-order">
      <p>{plan.fixedOrder?.length ? t("clusterRuns.fixedOrderSet", { order: plan.fixedOrder.join(", ") }) : t("clusterRuns.fixedOrderNone")}</p>
      {canOrder && !editing && (
        <div className="flex gap-2">
          <Button size="sm" variant="outline" onClick={() => { setValue((plan.fixedOrder ?? plan.order.map((n) => n.name)).join(", ")); setEditing(true); }}
            data-testid="cluster-run-fixed-order-edit">{t("clusterRuns.fixedOrderEdit")}</Button>
          {plan.fixedOrder?.length ? <Button size="sm" variant="ghost" disabled={saving} onClick={() => save(null)}>{t("clusterRuns.fixedOrderClear")}</Button> : null}
        </div>
      )}
      {canOrder && editing && (
        <div className="flex flex-wrap items-center gap-2">
          <input className="min-w-72 rounded-md border bg-background px-2 py-1 text-sm text-foreground" value={value}
            aria-label={t("clusterRuns.fixedOrderLabel")} onChange={(e) => setValue(e.target.value)} data-testid="cluster-run-fixed-order-input" />
          <Button size="sm" disabled={saving} onClick={() => save(value.split(",").map((v) => v.trim()).filter(Boolean))}>{t("common.save")}</Button>
          <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>{t("common.cancel")}</Button>
        </div>
      )}
    </div>
  );
}

/** The node page's line: the newest run of the node's cluster, linked to its page (nothing for a node in no cluster) */
export function NodeClusterRunLine({ nodeId }: { nodeId: string }) {
  const { t } = useI18n();
  const reload = useLiveReload();
  const [value, setValue] = useState<{ clusterId: string | null; cluster: string | null;
    run: { id: string; mode: string; state: string; outcome: string | null; startedAt: string } | null } | null>(null);
  useEffect(() => {
    let cancelled = false;
    apiClient.request<typeof value>(`/nodes/${nodeId}/cluster-run`, { showErrorToast: false }).then((res) => {
      if (!cancelled && res.ok) setValue(res.data);
    });
    return () => { cancelled = true; };
  }, [nodeId, reload]);
  if (!value?.clusterId || !value.run) return null;
  const run = value.run;
  return (
    <span className="inline-flex items-center gap-1 text-xs text-muted-foreground" data-testid="node-cluster-run">
      <FlaskConical className="size-3.5 shrink-0" aria-hidden="true" />
      <Link href={`/clusters/${value.clusterId}/runs/${run.id}`} className="hover:underline">
        {t("clusterRuns.nodeLine", { cluster: value.cluster ?? "-", time: formatDateTime(run.startedAt) })}
      </Link>
      <StateText tone={outcomeTone(run.outcome ?? run.state)}>{runStateText(t, run)}</StateText>
    </span>
  );
}
