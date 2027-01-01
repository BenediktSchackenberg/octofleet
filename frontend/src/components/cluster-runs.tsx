"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { AlertTriangle, Bot, FileCode, FlaskConical, Link2, ListChecks, ListOrdered, OctagonX, PlayCircle, Save, X } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime, formatNumber } from "@/lib/format";
import { useLiveReload } from "@/hooks/useLiveReload";
import { Section, StateText } from "@/components/ui/facts";
import { clusterHoldText, type ClusterHoldProblem } from "@/components/cluster-install-wait";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { CLUSTER_STEPS, acceptKey, fitTone, isActive, outcomeTone, type ClusterRunSettings, type ClusterRunSummary, type GuestNodes, type KillAnswer, type KillState,
  type NodeCapacity, type PlannedNode, type PlannedTurn, type Refusal, type RelatedCluster, type RestartWait, type RunAccept, type RunHeld, type RunMode, type RunPlan } from "@/lib/cluster-runs";
import * as Node from "@/lib/cim-codes/mscluster-node";
import { minutesText } from "@/lib/run-node-status";
import { capacityText, fieldText, stopActionText, type RunTextLocale } from "@/lib/run-text";
import { ClusterAuOptions } from "@/components/au-options";
import { RunModeFields, runModeSuffix, type RunModeChoice } from "@/components/cluster-run-mode";
import { ClusterStageLimit } from "@/components/cluster-run-stage";
import { BusyButton } from "@/components/ui/busy-button";

type T = (k: string, p?: Record<string, string | number>) => string;
/** the newest runs on the cluster page; all of them on /clusters/<id>/runs */
const SECTION_RUNS = 5;

/** "Pretend run · finished · would stop" - the run's mode, state and outcome in words */
/** The server keeps a reason (hold release, runs-only off, kill switch) up to 500 characters */
const REASON_MAX = 500;

export function runStateText(t: T, run: { mode: string; state: string; outcome: string | null; held?: RunHeld | null;
  restartWait?: RestartWait | null }): string {
  const parts = [t(`clusterRuns.mode.${run.mode}`), t(run.held?.since ? "clusterRuns.held.state" : run.restartWait?.waiting ? "clusterRuns.restartWait.state"
    : `clusterRuns.state.${run.state}`)];
  if (run.outcome && run.outcome !== run.state) parts.push(t(`clusterRuns.outcome.${run.outcome}`));
  return parts.join(" · ");
}

/** Where an active run is: "NODE2 (2 of 3): Drain runs." - on the run's page and in the cluster list */
export function runPlaceText(t: T, run: { mode: string; phase: string | null; currentStep: string | null; node: string | null;
  position: number | null; count: number; stage?: { total: number; installing: number; ended: number } | null }): string {
  if (run.currentStep && CLUSTER_STEPS.includes(run.currentStep)) {
    // the whole cluster at once: no single node
    const step = t(`clusterRuns.step.${run.currentStep}`);
    return run.currentStep === "stage_install_all" && run.phase === "execute"
      ? t("clusterRuns.atStage.installing", { count: run.stage?.total ?? run.count, installing: run.stage?.installing ?? 0, ended: run.stage?.ended ?? 0 })
      : t(`clusterRuns.atStage.${run.phase ?? "preview"}`, { count: run.count, step });
  }
  if (!run.node) return t("clusterRuns.state.running");
  const place = { node: run.node, position: run.position ?? 0, count: run.count };
  return run.mode === "pretend" || !run.currentStep ? t("clusterRuns.atNode", place)
    : t(`clusterRuns.atStep.${run.phase ?? "execute"}`, { ...place, step: t(`clusterRuns.step.${run.currentStep}`) });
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

/** The guest clusters' nodes (VMs on this cluster, moved live during the run), as their agents last reported them */
export function GuestClusterNodes({ t, guests }: { t: T; guests: GuestNodes[] | undefined }) {
  if (!guests || guests.length === 0) return null;
  return (
    <ul className="space-y-1 text-sm" data-testid="cluster-run-guests">
      {guests.map((g) => (
        <li key={g.clusterId} className="flex flex-wrap items-baseline gap-x-1.5">
          <span>{t("clusterRuns.guestNodes", { name: g.name ?? "-", time: g.readAt ? formatDateTime(g.readAt) : "-" })}</span>
          {g.ok && g.nodes.length > 0
            ? g.nodes.map((n, i) => (
                <span key={n.name}>
                  {n.name}{" "}
                  <StateText tone={n.state === Node.UP ? "good" : n.state === Node.PAUSED ? "warn" : "bad"}>{n.stateName ?? "-"}</StateText>
                  {i < g.nodes.length - 1 ? " ·" : ""}
                </span>
              ))
            : <span className="text-muted-foreground">{t("clusterRuns.guestNodesUnknown")}</span>}
        </li>
      ))}
    </ul>
  );
}

/** The cluster page's "Cluster runs" section: the newest runs, a pretend run (nothing changes on the cluster) and a
 *  confirmed run (every changing step waits for a click) - the plan (order and why) and what stands in the way are
 *  shown before either starts - and the cluster's kill switch. */
export function ClusterRunsSection({ clusterId }: { clusterId: string }) {
  const { t, locale } = useI18n();
  const { hasPermission } = useAuth();
  const router = useRouter();
  const reload = useLiveReload();
  const canRun = hasPermission("clusters:run");
  const canOrder = hasPermission("settings:write");
  const [runs, setRuns] = useState<ClusterRunSummary[] | null>(null);
  const [total, setTotal] = useState(0);
  const [plan, setPlan] = useState<RunPlan | null>(null);
  const [planMode, setPlanMode] = useState<RunMode | null>(null);
  const [starting, setStarting] = useState(false);
  const [options, setOptions] = useState<RunOptions>({ when: "window", whenReason: "", maxRetriesPerNode: 0, maxFailedNodes: 0, staged: false, stagedOnFail: "stop" });
  // the admin's OK for VMs that are no cluster role and roles that need one: sent with the start, kept with the run
  const [accept, setAccept] = useState<RunAccept>({ vms: [], roles: [], drivers: [] });
  const [kill, setKill] = useState<ClusterRunSettings | null>(null);
  const [killTick, setKillTick] = useState(0);
  const planOpen = planMode !== null;

  useEffect(() => {
    let cancelled = false;
    apiClient.request<ClusterRunSettings>(`/clusters/${clusterId}/run-settings`, { showErrorToast: false }).then((res) => {
      if (!cancelled && res.ok && res.data) setKill(res.data);
    });
    return () => { cancelled = true; };
  }, [clusterId, reload, killTick]);

  useEffect(() => {
    let cancelled = false;
    apiClient.request<{ runs: ClusterRunSummary[]; total: number }>(`/clusters/${clusterId}/runs?limit=${SECTION_RUNS}`, { showErrorToast: false }).then((res) => {
      if (cancelled) return;
      setRuns(res.ok && res.data ? res.data.runs : []);
      setTotal(res.ok && res.data ? res.data.total : 0);
    });
    return () => { cancelled = true; };
  }, [clusterId, reload, killTick]);

  const planAsked = useRef(0);  // only the answer to the last question counts: a late one belongs to another choice
  const loadPlan = useCallback(async (mode: RunMode, choice: RunModeChoice, keep = false) => {
    const asked = ++planAsked.current;
    if (!keep) setPlan(null);
    const res = await apiClient.request<RunPlan>(`/clusters/${clusterId}/run-plan?mode=${mode}&when=${choice.when}&staged=${choice.staged}`);
    if (res.ok && res.data && asked === planAsked.current) setPlan(res.data);
  }, [clusterId]);

  const open = async (mode: RunMode) => {
    // every dialog starts with the usual run; an automatic one with what the cluster's automatic runs do
    const next: RunOptions = { ...options, when: "window", whenReason: "", staged: mode === "auto" && !!kill?.auto.staged };
    setOptions(next);
    setPlanMode(mode);
    await loadPlan(mode, next);
  };

  const start = async () => {
    if (!planMode) return;
    setStarting(true);
    const body = planMode === "pretend" ? { mode: planMode, accept, when: options.when, staged: options.staged }
      : { mode: planMode, accept, ...options };
    const res = await apiClient.request<{ id: string }>(`/clusters/${clusterId}/runs`, {
      method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    setStarting(false);
    if (res.ok && res.data) {
      toast.success(t(planMode === "pretend" ? "clusterRuns.startedToast" : planMode === "auto" ? "clusterRuns.startedAutoToast" : "clusterRuns.startedConfirmToast"));
      router.push(`/clusters/${clusterId}/runs/${res.data.id}`);
    } else {
      toast.error(t("clusterRuns.startFailed"), { description: res.error ?? undefined });
      await loadPlan(planMode, options);
    }
  };

  // the plan's refusals depend on the choice: an ad hoc run needs no open window, a staged one asks for more
  const changeOptions = (next: RunOptions) => {
    setOptions(next);
    if (planMode && (next.when !== options.when || next.staged !== options.staged)) void loadPlan(planMode, next, true);
  };

  const setClusterKill = async (on: boolean, reason: string | null) => {
    const res = await apiClient.request<KillAnswer>(`/clusters/${clusterId}/kill-switch`, {
      method: "PUT", body: JSON.stringify({ on, reason }), headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    if (res.ok) { killToast(t, on, res.data); setKillTick((n) => n + 1); }
    else toast.error(t("clusterRuns.killFailed"), { description: res.error ?? undefined });
  };

  const active = runs?.find((r) => isActive(r.state));
  return (
    <Section title={t("clusterRuns.title")} icon={FlaskConical} testId="cluster-runs"
      action={canRun && !planOpen
        ? <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="outline" onClick={() => open("pretend")} disabled={!!active} data-testid="cluster-run-pretend">
              <FlaskConical aria-hidden="true" />{t("clusterRuns.pretendRun")}
            </Button>
            <Button size="sm" variant="outline" onClick={() => open("confirm")} disabled={!!active} data-testid="cluster-run-confirm">
              <ListChecks aria-hidden="true" />{t("clusterRuns.confirmRun")}
            </Button>
            {kill?.auto.on && (
              <Button size="sm" variant="outline" onClick={() => open("auto")} disabled={!!active} data-testid="cluster-run-auto">
                <Bot aria-hidden="true" />{t("clusterRuns.autoRun")}
              </Button>
            )}
          </div>
        : undefined}>
      <p className="mb-2 text-sm text-muted-foreground" data-testid="cluster-runs-purpose">{t("clusterRuns.purpose")}</p>
      {/* C9-5: the introduction on request (user 2026-12-20: "could also be a link or expandable") */}
      <details className="mb-5 text-sm" data-testid="cluster-runs-intro">
        <summary className="cursor-pointer text-primary hover:underline">{t("clusterRuns.introSummary")}</summary>
        <p className="mt-1 text-muted-foreground">{t("clusterRuns.intro")}</p>
      </details>
      {kill && <KillSwitchLine t={t} scope="cluster" state={kill.cluster} global={kill.global} canEdit={canRun} onSet={setClusterKill} />}
      <ClusterInstallHoldLine t={t} clusterId={clusterId} canClear={canRun} reload={reload} />
      <RunsOnlyLine t={t} clusterId={clusterId} canEdit={canRun} reload={reload} />
      <ClusterAuOptions clusterId={clusterId} reload={reload} />
      {kill && <AutoRunsBlock t={t} locale={locale} clusterId={clusterId} state={kill} canRun={canRun} canScripts={hasPermission("settings:write")}
        onChanged={() => setKillTick((n) => n + 1)} />}
      {planMode && <PlanPanel t={t} mode={planMode} plan={plan} starting={starting} options={options} onOptions={changeOptions}
        onStart={start} onClose={() => setPlanMode(null)} accept={accept} onAccept={setAccept} canOrder={canOrder}
        clusterId={clusterId} onReload={() => loadPlan(planMode, options)} />}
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
            <TableCell>{r.held?.since || r.restartWait?.waiting ? <StateText tone="warn">{runStateText(t, r)}</StateText> : runStateText(t, r)}{runModeSuffix(t, r.settings)}</TableCell>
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

/** A kill switch: its state, who switched it and why; On asks for a reason, Off needs one click. `global` is shown
 *  with the cluster's (the global one stops every cluster's runs; it is switched in Settings -> Failover clusters). */
/** C8-14: whether the cluster's installs are held and why (the gate's own decision), as of the last cluster read; a
 *  failed or stopped run's hold can be cleared by an admin with a reason (audited), the cluster's own state not */
export function ClusterInstallHoldLine({ t, clusterId, canClear, reload }: { t: T; clusterId: string; canClear: boolean; reload: unknown }) {
  const { prompt, dialog } = useConfirm();
  const [hold, setHold] = useState<ClusterHold | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let cancelled = false;
    apiClient.request<ClusterHold>(`/clusters/${clusterId}/install-hold`,
      { showErrorToast: false }).then((res) => { if (!cancelled && res.ok && res.data) setHold({ ...res.data, readAt: Date.now() }); });
    return () => { cancelled = true; };
  }, [clusterId, reload, tick]);
  if (!hold) return null;
  if (!hold.held) return <ClusterReadAge t={t} clusterId={clusterId} hold={hold} />;
  const left = hold.problems.find((p) => p.c === "run_left");
  const clear = async () => {
    if (!left?.run_id) return;
    const reason = await prompt({ title: t("clusterWindow.hold.clearTitle"), body: t("clusterWindow.hold.clearBody", { nodes: left.nodes ?? "" }),
      label: t("clusterRuns.reasonLabel"), maxLength: REASON_MAX, confirmLabel: t("clusterWindow.hold.clearButton"),
      testId: "cluster-hold-clear-prompt" });
    if (reason === null) return;
    const res = await apiClient.request(`/cluster-runs/${left.run_id}/clear-hold`, {
      method: "POST", body: JSON.stringify({ reason }), headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    if (res.ok) { toast.success(t("clusterWindow.hold.cleared")); setTick((n) => n + 1); }
    else toast.error(t("clusterWindow.hold.clearFailed"), { description: res.error ?? undefined });
  };
  return (
    <div className="mb-5 space-y-1 text-sm" role="status" data-testid="cluster-install-hold">
      {dialog}
      <div className="flex flex-wrap items-center gap-2">
        <AlertTriangle className="size-4 shrink-0 text-amber-600 dark:text-amber-400" aria-hidden="true" />
        <span className="font-medium underline decoration-dotted underline-offset-4" title={t("clusterWindow.hold.hint")}>{t("clusterWindow.hold.title")}:</span>
        <StateText tone="warn">{clusterHoldText(t, hold.problems)}</StateText>
        {left?.run_id && <Link href={`/clusters/${clusterId}/runs/${left.run_id}`} className="text-primary hover:underline">{t("clusterWindow.hold.run")}</Link>}
        {canClear && left?.run_id && (
          <Button size="sm" variant="outline" onClick={clear} data-testid="cluster-install-hold-clear">{t("clusterWindow.hold.clear")}</Button>
        )}
      </div>
      <ClusterReadAge t={t} clusterId={clusterId} hold={hold} />
    </div>
  );
}

/** C8-11: whether the cluster's installs go only through cluster runs (the default); an
 *  admin opts out on purpose (with a reason) - audited */
interface RunsOnly { on: boolean; set: boolean | null; by: string | null; at: string | null; reason: string | null }

type RunsOnlyChoice = "on" | "off";
const RUNS_ONLY_CHOICES: RunsOnlyChoice[] = ["on", "off"];

export function RunsOnlyLine({ t, clusterId, canEdit, reload }: { t: T; clusterId: string; canEdit: boolean; reload: unknown }) {
  const [state, setState] = useState<RunsOnly | null>(null);
  const [tick, setTick] = useState(0);
  const [editing, setEditing] = useState(false);
  useEffect(() => {
    let cancelled = false;
    apiClient.request<RunsOnly>(`/clusters/${clusterId}/runs-only`, { showErrorToast: false })
      .then((res) => { if (!cancelled && res.ok && res.data) setState(res.data); });
    return () => { cancelled = true; };
  }, [clusterId, reload, tick]);
  if (!state) return null;
  const why = state.set === null
    ? t("clusterRuns.runsOnly.byDefault")
    : t("clusterRuns.runsOnly.setBy", { by: state.by ?? "-", time: state.at ? formatDateTime(state.at) : "-" }) + (state.reason ? ` - ${state.reason}` : "");
  return (
    <div className="mb-3 space-y-1 text-sm" data-testid="cluster-runs-only" data-on={state.on ? "true" : "false"}>
      {/* one button that stays where it is and says the same in every state: two that changed places let a second click
          undo the first */}
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{t("clusterRuns.runsOnly.title")}:</span>
        {canEdit && <Button size="sm" variant="outline" onClick={() => setEditing(true)} data-testid="cluster-runs-only-change">{t("clusterRuns.runsOnly.change")}</Button>}
        {state.on ? <StateText tone="good">{t("clusterRuns.runsOnly.on")}</StateText> : <span>{t("clusterRuns.runsOnly.off")}</span>}
        <span className="min-w-0 text-xs text-muted-foreground wrap-anywhere">({why})</span>
      </div>
      <p className="text-xs text-muted-foreground">{t(state.on ? "clusterRuns.runsOnly.onHint" : "clusterRuns.runsOnly.offHint")}</p>
      {editing && <RunsOnlyDialog t={t} clusterId={clusterId} state={state} onClose={() => setEditing(false)}
        onSaved={() => { setEditing(false); setTick((n) => n + 1); }} />}
    </div>
  );
}

/** The two choices, each with what it does; nothing changes before Save, and letting installs go outside runs needs a reason */
function RunsOnlyDialog({ t, clusterId, state, onClose, onSaved }: {
  t: T; clusterId: string; state: RunsOnly; onClose: () => void; onSaved: () => void;
}) {
  const now: RunsOnlyChoice = state.on ? "on" : "off";
  const [choice, setChoice] = useState<RunsOnlyChoice>(now);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async () => {
    setBusy(true);
    setError(null);
    const res = await apiClient.request(`/clusters/${clusterId}/runs-only`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, showErrorToast: false,
      body: JSON.stringify({ on: choice === "on", reason: choice === "off" ? reason.trim() : null }),
    });
    setBusy(false);
    if (!res.ok) { setError(res.error || t("clusterRuns.runsOnly.failed")); return; }
    toast.success(t("clusterRuns.runsOnly.saved"));
    onSaved();
  };
  return (
    <Dialog open onOpenChange={(open) => { if (!open && !busy) onClose(); }}>
      <DialogContent className="max-h-[90vh] max-w-lg overflow-y-auto" data-testid="cluster-runs-only-dialog">
        <DialogHeader>
          <DialogTitle>{t("clusterRuns.runsOnly.dialogTitle")}</DialogTitle>
          <DialogDescription>{t("clusterRuns.runsOnly.dialogText")}</DialogDescription>
        </DialogHeader>
        <fieldset className="space-y-3">
          <legend className="sr-only">{t("clusterRuns.runsOnly.title")}</legend>
          {RUNS_ONLY_CHOICES.map((value) => (
            <label key={value} className="flex items-start gap-2 text-sm">
              <input type="radio" name="runs-only" value={value} checked={choice === value} onChange={() => setChoice(value)} className="mt-1" />
              <span className="min-w-0">
                {t(`clusterRuns.runsOnly.choices.${value}`)}
                {value === now && <span className="text-muted-foreground"> · {t("clusterRuns.runsOnly.current")}</span>}
                <span className="block text-xs text-muted-foreground">
                  {t(`clusterRuns.runsOnly.effects.${value}`)}
                </span>
              </span>
            </label>
          ))}
        </fieldset>
        {choice === "off" && now !== "off" && (
          <div className="grid gap-1.5">
            <Label htmlFor="runs-only-reason">{t("clusterRuns.runsOnly.reason")}</Label>
            <Input id="runs-only-reason" value={reason} onChange={(e) => setReason(e.target.value)} maxLength={REASON_MAX} autoComplete="off"
              data-testid="cluster-runs-only-reason" />
          </div>
        )}
        {error && <p role="alert" className="text-sm text-red-600 dark:text-red-500 wrap-anywhere">{error}</p>}
        <DialogFooter className="gap-2">
          <Button variant="outline" onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
          <BusyButton onAction={() => save()} disabled={busy || choice === now || (choice === "off" && !reason.trim())}
            data-testid="cluster-runs-only-save">{t("common.save")}</BusyButton>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

interface ClusterHold {
  held: boolean; problems: ClusterHoldProblem[]; as_of: string | null;
  /** C8-15: a real run changed the cluster after its last read */
  changedSince: { runId: string; at: string; step: string; node: string | null } | null;
  /** when the page asked (for "x min ago") */
  readAt?: number;
}

/** C8-15: "Cluster read as of 21:16 (11 min ago) - a run changed the cluster since (drain of NODE3, 21:22)" */
export function ClusterReadAge({ t, clusterId, hold }: { t: T; clusterId: string; hold: ClusterHold }) {
  const minutes = hold.as_of && hold.readAt ? Math.max(0, Math.round((hold.readAt - new Date(hold.as_of).getTime()) / 60000)) : null;
  const c = hold.changedSince;
  return (
    <p className="mb-3 text-xs text-muted-foreground" data-testid="cluster-read-age" data-changed={c ? "true" : "false"}>
      {hold.as_of ? t("clusterWindow.read.asOf", { time: formatDateTime(hold.as_of), minutes: minutes ?? 0 }) : t("clusterWindow.hold.notRead")}
      {c && (
        <>{" - "}<StateText tone="warn">{t("clusterWindow.read.changedSince", {
          step: t(`clusterRuns.step.${c.step}`), node: c.node ?? "-", time: formatDateTime(c.at) })}</StateText>
        {" "}<Link href={`/clusters/${clusterId}/runs/${c.runId}`} className="text-primary hover:underline">{t("clusterWindow.hold.run")}</Link></>
      )}
    </p>
  );
}

/** What the switch did: how many runs wait now, and which nodes are emptied meanwhile */
export function killToast(t: T, on: boolean, answer: KillAnswer | null | undefined) {
  const runs = answer?.runsHeld ?? [];
  const emptied = runs.map((r) => r.emptied).filter((n): n is string => !!n);
  if (!on) { toast.success(t("clusterRuns.killOffToast"), { description: t("clusterRuns.killOffNext") }); return; }
  toast.success(t("clusterRuns.killOnToast"), { description: [
    t(runs.length ? "clusterRuns.killHolds" : "clusterRuns.killHoldsNone", { count: runs.length }),
    emptied.length ? t("clusterRuns.killEmptied", { nodes: emptied.join(", ") }) : ""].filter(Boolean).join(" ") });
}

export function KillSwitchLine({ t, scope, state, global, canEdit, onSet }: {
  t: T; scope: "cluster" | "global"; state: KillState; global?: KillState; canEdit: boolean;
  onSet: (on: boolean, reason: string | null) => void;
}) {
  const { prompt, dialog } = useConfirm();
  const switchOn = async () => {
    const reason = await prompt({ title: t(`clusterRuns.killTitle.${scope}`), body: `${t(`clusterRuns.killHint.${scope}`)} ${t("clusterRuns.killReasonPrompt")}`,
      label: t("clusterRuns.reasonLabel"), maxLength: REASON_MAX, tone: "danger", testId: `cluster-run-kill-${scope}-prompt` });
    if (reason === null) return;
    onSet(true, reason);
  };
  return (
    <div className="mb-5 space-y-1 text-sm" data-testid={`cluster-run-kill-${scope}`} data-on={state.on ? "true" : "false"}>
      {dialog}
      <div className="flex flex-wrap items-center gap-2">
        <OctagonX className={`size-4 shrink-0 ${state.on ? "text-red-600 dark:text-red-400" : "text-muted-foreground"}`} aria-hidden="true" />
        <span className="font-medium">{t(`clusterRuns.kill.${scope}`)}:</span>
        {state.on
          ? <StateText tone="bad">{t("clusterRuns.killOn", { by: state.by ?? "-", time: state.at ? formatDateTime(state.at) : "-" })}{state.reason ? ` - ${state.reason}` : ""}</StateText>
          : <span className="text-muted-foreground">{t("clusterRuns.killOff")}</span>}
        {canEdit && (state.on
          ? <Button size="sm" variant="outline" onClick={() => onSet(false, null)} data-testid={`cluster-run-kill-${scope}-off`}>{t("clusterRuns.killSwitchOff")}</Button>
          : <Button size="sm" variant="outline" className="text-red-600 dark:text-red-400" onClick={switchOn} data-testid={`cluster-run-kill-${scope}-on`}>{t("clusterRuns.killSwitchOn")}</Button>)}
      </div>
      <p className="text-xs text-muted-foreground">{t(state.on ? "clusterRuns.killOnNext" : `clusterRuns.killHint.${scope}`)}</p>
      {global?.on && (
        <p className="text-red-700 dark:text-red-400" data-testid="cluster-run-kill-global-on">
          {t("clusterRuns.killGlobalOn", { by: global.by ?? "-" })}{global.reason ? ` - ${global.reason}` : ""}
        </p>
      )}
    </div>
  );
}

/** Automatic runs of the cluster: on or off (switched on only after N successful confirmed runs), and the cluster's
 *  pre/post scripts (their text and the editor only for settings:write; others see whether they are set) */
function AutoRunsBlock({ t, locale, clusterId, state, canRun, canScripts, onChanged }: {
  t: T; locale: RunTextLocale; clusterId: string; state: ClusterRunSettings; canRun: boolean; canScripts: boolean; onChanged: () => void;
}) {
  const [scripts, setScripts] = useState<{ pre: string; post: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const enough = state.confirmedRuns >= state.confirmedRunsRequired;
  const setStaged = async (staged: boolean) => {
    const res = await apiClient.request(`/clusters/${clusterId}/auto`, {
      method: "PUT", body: JSON.stringify({ staged }), headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    if (res.ok) toast.success(t(staged ? "clusterRuns.autoStaged.savedOn" : "clusterRuns.autoStaged.savedOff"));
    else toast.error(t("clusterRuns.autoStaged.failed"), { description: res.error ?? undefined });
    onChanged();
  };
  const setAuto = async (on: boolean) => {
    const res = await apiClient.request(`/clusters/${clusterId}/auto`, {
      method: "PUT", body: JSON.stringify({ on }), headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    if (res.ok) toast.success(t(on ? "clusterRuns.autoOnToast" : "clusterRuns.autoOffToast"));
    else toast.error(t("clusterRuns.autoFailed"), { description: res.error ?? undefined });
    onChanged();
  };
  const editScripts = async () => {
    const res = await apiClient.request<{ pre: string | null; post: string | null }>(`/clusters/${clusterId}/scripts`, { showErrorToast: false });
    if (res.ok && res.data) setScripts({ pre: res.data.pre ?? "", post: res.data.post ?? "" });
  };
  const saveScripts = async () => {
    if (!scripts) return;
    setSaving(true);
    const res = await apiClient.request(`/clusters/${clusterId}/scripts`, {
      method: "PUT", body: JSON.stringify({ pre: scripts.pre || null, post: scripts.post || null }),
      headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    setSaving(false);
    if (res.ok) { toast.success(t("clusterRuns.scriptsSaved")); setScripts(null); onChanged(); }
    else toast.error(t("clusterRuns.scriptsFailed"), { description: res.error ?? undefined });
  };
  const digest = (d: { length: number } | null) => d ? t("clusterRuns.scriptSet", { count: d.length }) : t("clusterRuns.scriptNone");
  return (
    <details className="mb-6 text-sm" data-testid="cluster-run-auto-block">
      <summary className="cursor-pointer" data-testid="cluster-run-auto-summary">
        <span className="inline-flex flex-wrap items-center gap-2 align-middle" data-testid="cluster-run-auto-state" data-on={state.auto.on ? "true" : "false"}>
          <Bot className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <span className="font-medium">{t("clusterRuns.autoTitle")}:</span>
          {state.auto.on
            ? <StateText tone={state.auto.paused ? "warn" : "good"}>{t(state.auto.paused ? "clusterRuns.autoPaused" : "clusterRuns.autoOn", { by: state.auto.by ?? "-", time: state.auto.at ? formatDateTime(state.auto.at) : "-" })}</StateText>
            : <span className="text-muted-foreground">{t("clusterRuns.autoOff")}</span>}
          {state.auto.staged && <span className="text-muted-foreground">· {t("clusterRuns.stagedChoice.short")}</span>}
          {state.auto.blocked && <StateText tone="warn">{t("clusterRuns.autoBlockedShort")}</StateText>}
          <span className="text-muted-foreground" data-testid="cluster-run-auto-count">
            {t("clusterRuns.autoCount", { count: state.confirmedRuns, required: state.confirmedRunsRequired })}
          </span>
          <span className="text-muted-foreground">· {t("clusterRuns.scriptsTitle")}: {t("clusterRuns.scriptPre")} {digest(state.scripts.pre)} · {t("clusterRuns.scriptPost")} {digest(state.scripts.post)}</span>
        </span>
      </summary>
      {!state.auto.on && state.auto.offReason && (
        <p className="mt-1 text-amber-700 dark:text-amber-400" data-testid="cluster-run-auto-off-reason">{t("clusterRuns.autoOffReason", { reason: fieldText(locale, state.auto, "offReason") })}</p>
      )}
      {state.auto.blocked && (
        <div className="mt-1 text-amber-700 dark:text-amber-400" data-testid="cluster-run-auto-blocked">
          <p>{t("clusterRuns.autoBlocked", { time: state.auto.blocked.at ? formatDateTime(state.auto.blocked.at) : "-" })}</p>
          <ul className="list-disc space-y-0.5 pl-5">
            {state.auto.blocked.refusals.map((r, i) => <li key={`${r.code}-${i}`} className="wrap-anywhere">{refusalText(t, locale, r)}</li>)}
          </ul>
        </div>
      )}
      {state.auto.on && state.auto.paused && (
        <div className="mt-1 space-y-1" data-testid="cluster-run-auto-paused">
          <p className="text-amber-700 wrap-anywhere dark:text-amber-400">{t("clusterRuns.autoPausedText", {
            by: state.auto.paused.by ?? "-", time: state.auto.paused.at ? formatDateTime(state.auto.paused.at) : "-" })}
            {state.auto.paused.reason ? ` ${t("clusterRuns.when.lineReason", { reason: state.auto.paused.reason })}` : ""}</p>
          {state.cluster.on || state.global.on
            ? <p className="text-xs text-muted-foreground">{t("clusterRuns.held.switchOn")}</p>
            : canRun && <BusyButton size="sm" variant="outline" onAction={() => setAuto(true)} data-testid="cluster-run-auto-continue">{t("clusterRuns.autoContinue")}</BusyButton>}
        </div>
      )}
      <div className="mt-2 space-y-2 border-l-2 border-foreground/25 pl-4">
      <div className="flex flex-wrap items-center gap-2">
        {canRun && (state.auto.on
          ? <Button size="sm" variant="outline" onClick={() => setAuto(false)} data-testid="cluster-run-auto-off">{t("clusterRuns.killSwitchOff")}</Button>
          : <Button size="sm" variant="outline" onClick={() => setAuto(true)} disabled={!enough} data-testid="cluster-run-auto-on"
              title={enough ? undefined : t("clusterRuns.autoNeedsRuns", { required: state.confirmedRunsRequired })}>{t("clusterRuns.killSwitchOn")}</Button>)}
      </div>
      {!state.auto.on && !enough && <p className="text-xs text-muted-foreground">{t("clusterRuns.autoNeedsRuns", { required: state.confirmedRunsRequired })}</p>}
      <p className="text-xs text-muted-foreground">{t(state.auto.staged ? "clusterRuns.autoHintStaged" : "clusterRuns.autoHint")}</p>
      <label className="flex max-w-3xl items-start gap-2">
        <input type="checkbox" className="mt-1" checked={!!state.auto.staged} disabled={!canRun} data-testid="cluster-run-auto-staged"
          onChange={(e) => void setStaged(e.target.checked)} />
        <span className="min-w-0">
          {t("clusterRuns.stagedChoice.label")}
          <span className="block text-xs text-muted-foreground">{t("clusterRuns.autoStaged.hint")}</span>
        </span>
      </label>
      {state.auto.staged && state.stageLimit && <ClusterStageLimit t={t} clusterId={clusterId} limit={state.stageLimit} canEdit={canRun} onSaved={onChanged} />}
      <p className="text-xs text-muted-foreground" data-testid="cluster-run-auto-when">{t("clusterRuns.autoStaged.when")}</p>
      <div className="flex flex-wrap items-center gap-2" data-testid="cluster-run-scripts">
        <FileCode className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        <span className="font-medium">{t("clusterRuns.scriptsTitle")}:</span>
        <span className="text-muted-foreground">{t("clusterRuns.scriptPre")} {digest(state.scripts.pre)} · {t("clusterRuns.scriptPost")} {digest(state.scripts.post)}</span>
        {canScripts && !scripts && <Button size="sm" variant="outline" onClick={editScripts} data-testid="cluster-run-scripts-edit">{t("common.edit")}</Button>}
      </div>
      {scripts && (
        <div className="space-y-2 border-l-2 border-foreground/25 pl-4" data-testid="cluster-run-scripts-editor">
          <p className="text-xs text-muted-foreground">{t("clusterRuns.scriptsHint")}</p>
          {(["pre", "post"] as const).map((k) => (
            <label key={k} className="block space-y-1">
              <span className="font-medium">{t(k === "pre" ? "clusterRuns.scriptPreLabel" : "clusterRuns.scriptPostLabel")}</span>
              <textarea value={scripts[k]} onChange={(e) => setScripts({ ...scripts, [k]: e.target.value })} rows={5} spellCheck={false}
                maxLength={20000} className="w-full rounded-md border bg-background px-2 py-1 font-mono text-xs" data-testid={`cluster-run-script-${k}`} />
            </label>
          ))}
          <div className="flex gap-2">
            <BusyButton size="sm" onAction={saveScripts} disabled={saving} data-testid="cluster-run-scripts-save"><Save aria-hidden="true" />{t("common.save")}</BusyButton>
            <Button size="sm" variant="outline" onClick={() => setScripts(null)}>{t("common.cancel")}</Button>
          </div>
        </div>
      )}
      </div>
    </details>
  );
}

type RunOptions = RunModeChoice & { maxRetriesPerNode: number; maxFailedNodes: number; stagedOnFail: "stop" | "skip_node" };

/** What a measured turn's time adds to the longest turn and its margin: the scripts, and after the last node the rebalance */
function turnAdds(t: T, turn: PlannedTurn): string {
  return (turn.scripts ? t("clusterRuns.turnScripts", { duration: minutesText(turn.scripts) }) : "")
    + (turn.rebalance ? t("clusterRuns.turnRebalance", { duration: minutesText(turn.rebalance) }) : "");
}

/** What a run does with a node: install N updates, restart only, not touched, or unknown */
/** C8-10: what the run would install on the node and where it comes from (the same source as the install step):
 *  "Deployment <name>: KB1, KB2", "Job <name>: ..."; updates that are installed and only wait for the restart; approved
 *  updates nothing waits for: "nothing waits - create a deployment first" - or, while the node waits for a restart, "restart
 *  first" */
export function PlannedInstalls({ t, node }: { t: T; node: PlannedNode }) {
  const installs = node.installs ?? [];
  const approved = node.approvedNotWaiting ?? [];
  const installed = node.installedWaiting ?? [];
  if (!installs.length && !approved.length && !installed.length) return null;
  return (
    <span className="block" data-testid="cluster-run-installs">
      {installs.map((i) => (
        <span key={i.instance} className="block text-muted-foreground" data-testid="cluster-run-install">
          {i.deployment
            ? t("clusterRuns.installs.deployment", { name: i.deployment.name, updates: i.updates.join(", ") || "-" })
            : t("clusterRuns.installs.job", { name: i.job, updates: i.updates.join(", ") || "-" })}
          {i.leftOut.length > 0 && <> {t("clusterRuns.installs.leftOut", { updates: i.leftOut.join(", ") })}</>}
          {i.afterRestart && <> <StateText tone="warn">{t("clusterRuns.installs.afterRestart")}</StateText></>}
        </span>
      ))}
      {installed.length > 0 && (
        <span className="block" data-testid="cluster-run-installed-waiting">
          {t("clusterRuns.installs.installedWaiting", { count: installed.length, updates: installed.slice(0, 10).join(", ") + (installed.length > 10 ? ", ..." : "") })}
        </span>
      )}
      {approved.length > 0 && (
        <span className="block" data-testid="cluster-run-approved-not-waiting">
          <StateText tone="warn">
            {t(node.restartFirst ? "clusterRuns.installs.restartFirst" : installs.length ? "clusterRuns.installs.approvedAlso" : "clusterRuns.installs.nothingWaits",
              { count: approved.length, updates: approved.slice(0, 10).join(", ") + (approved.length > 10 ? ", ..." : "") })}
          </StateText>
        </span>
      )}
    </span>
  );
}

export function touchText(t: T, n: PlannedNode): string {
  if (n.touch === "install") return t("clusterRuns.touch.install", { count: n.updates?.length ?? 0 });
  return n.touch ? t(`clusterRuns.touch.${n.touch}`) : "-";
}

// the plan's table: every cell wraps (long names too) and starts at the top
const PLAN_HEAD = "whitespace-normal align-bottom";
const PLAN_CELL = "whitespace-normal align-top [overflow-wrap:anywhere]";

/** C8-2: in the reader's number format ("72,0 GB" in German) */
const gb = (mb: number) => `${formatNumber(mb / 1024, { minimumFractionDigits: 1, maximumFractionDigits: 1 })} GB`;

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


/** The plan of a run before it starts: the order with the reason per node, what stands in the way, Start. A confirmed
 *  run also asks for its retries and the failed nodes it may leave behind (CAU's -MaxRetriesPerNode / -MaxFailedNodes). */
function PlanPanel({ t, mode, plan, starting, options, onOptions, onStart, onClose, accept, onAccept, canOrder, clusterId, onReload }: {
  t: T; mode: RunMode; plan: RunPlan | null; starting: boolean; options: RunOptions; onOptions: (o: RunOptions) => void;
  onStart: () => void; onClose: () => void;
  accept: RunAccept; onAccept: (a: RunAccept) => void; canOrder: boolean; clusterId: string; onReload: () => Promise<void>;
}) {
  const { locale } = useI18n();
  const nodes = plan?.order.length ?? 0;
  const needsOk = (plan?.roleTypes ?? []).filter((k) => k.needsOk);
  // a VM without a role needs the OK only where its node may restart; on a node known not to restart it is information
  const askVms = (plan?.localVms ?? []).filter((v) => v.affected !== false);
  const infoVms = (plan?.localVms ?? []).filter((v) => v.affected === false);
  const driverOks = plan?.driverOks ?? [];
  // why Start is off, beside the button: the list of what stands in the way may be far above it
  const refusal = plan?.refusals[0];
  const blocked = !plan ? null : refusal?.code === "nothing_to_do" || (!refusal && !plan.canStart) ? t("clusterRuns.startBlocked.nothing") : refusal
    ? t(plan.refusals.length > 1 ? "clusterRuns.startBlocked.more" : "clusterRuns.startBlocked.one", { reason: refusalText(t, locale, refusal), count: plan.refusals.length - 1 })
    : mode !== "pretend" && options.when === "now" && !options.whenReason.trim() ? t("clusterRuns.startBlocked.reason") : null;
  const toggle = (list: "vms" | "roles" | "drivers", key: string, on: boolean) =>
    onAccept({ ...accept, [list]: on ? [...(accept[list] ?? []).filter((k) => k !== key), key] : (accept[list] ?? []).filter((k) => k !== key) });
  const number = (key: "maxRetriesPerNode" | "maxFailedNodes", max: number) => (
    <label className="flex items-center gap-2">
      <span className="w-56 text-muted-foreground">{t(`clusterRuns.option.${key}`)}</span>
      <input type="number" min={0} max={max} value={options[key]} data-testid={`cluster-run-${key}`}
        className="h-8 w-20 rounded-md border bg-background px-2 text-sm"
        onChange={(e) => onOptions({ ...options, [key]: Math.max(0, Math.min(max, Number(e.target.value) || 0)) })} />
    </label>
  );
  return (
    <div className="mb-6 space-y-3 border-l-2 border-foreground/25 pl-4" data-testid="cluster-run-plan" data-mode={mode}>
      <div className="flex items-center justify-between gap-2">
        <h3 className="flex items-center gap-1.5 text-sm font-semibold"><ListOrdered className="size-4" aria-hidden="true" />{t(`clusterRuns.planTitles.${mode}`)}</h3>
        <Button size="sm" variant="ghost" onClick={onClose} aria-label={t("common.close")}><X aria-hidden="true" /></Button>
      </div>
      <p className="text-sm text-muted-foreground">{t(mode === "pretend" ? "clusterRuns.planPretend"
        : mode === "auto" ? (options.staged ? "clusterRuns.planAutoStaged" : "clusterRuns.planAuto")
          : options.staged ? "clusterRuns.planConfirmStaged" : "clusterRuns.planConfirm")}</p>
      <RunModeFields t={t} mode={mode} value={options} onChange={(v) => onOptions({ ...options, ...v })} limit={plan?.stage?.limit ?? 0}
        limitField={plan?.stage && <ClusterStageLimit t={t} clusterId={clusterId} limit={plan.stage} canEdit onSaved={onReload} />} />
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
                      <PlannedInstalls t={t} node={n} />
                      {n.build && <span className="block text-muted-foreground">{t("clusterRuns.build", { build: n.build })}</span>}
                      {n.turn && (
                        // R3-4: the node's turn starts only when all of it fits into its open window
                        <span className="block" data-testid="cluster-run-turn">
                          <StateText tone={n.turn.fitsNow || options.when === "now" ? undefined : "warn"}>
                            {t(n.turn.source === "measured" ? "clusterRuns.turnMeasured" : "clusterRuns.turnLimits", {
                              duration: minutesText(n.turn.seconds), measured: minutesText(n.turn.measured ?? 0), margin: minutesText(n.turn.margin), adds: turnAdds(t, n.turn) })}
                            {" "}{options.when === "now" ? "" : n.turn.windowLeft === null ? t("clusterRuns.windowNone") : t(n.turn.fitsNow ? "clusterRuns.windowFits" : "clusterRuns.windowShort", { left: minutesText(n.turn.windowLeft) })}
                          </StateText>
                        </span>
                      )}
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
          {/* C9-2: once - where a real run is refused for it, the refusal below says it */}
          {plan.nothingToDo && !plan.refusals.some((r) => r.code === "nothing_to_do") && (
            <p className="text-sm" role="status" data-testid="cluster-run-nothing">{t("clusterRuns.nothingToDo")}</p>
          )}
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
          {(askVms.length > 0 || needsOk.length > 0 || driverOks.length > 0) && (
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
              {driverOks.map((d) => (
                // R3-3: drivers, firmware and updates of a kind not known install only with the OK for their node
                <label key={d.accept} className="flex items-start gap-2" data-testid="cluster-run-driver-ok">
                  <input type="checkbox" className="mt-1" checked={(accept.drivers ?? []).includes(d.accept)}
                    onChange={(e) => toggle("drivers", d.accept, e.target.checked)} />
                  <span>{t("clusterRuns.driverOk", {
                    node: d.node,
                    updates: d.updates.map((u) => `${u.kb} (${t(`clusterRuns.driverKind.${u.kind}`)}${u.title ? `: ${u.title}` : ""})`).join(", "),
                  })}</span>
                </label>
              ))}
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
          {mode !== "pretend" && (
            <div className="space-y-1 text-sm" data-testid="cluster-run-options">
              {number("maxRetriesPerNode", 5)}
              {number("maxFailedNodes", Math.max(0, nodes - 1))}
              <p className="text-xs text-muted-foreground">{t("clusterRuns.optionHint")}</p>
              {options.staged && (
                <label className="flex items-center gap-2">
                  <span className="w-56 text-muted-foreground">{t("clusterRuns.option.stagedOnFail")}</span>
                  <select value={options.stagedOnFail} data-testid="cluster-run-staged-on-fail"
                    className="h-8 rounded-md border bg-background px-2 text-sm"
                    onChange={(e) => onOptions({ ...options, stagedOnFail: e.target.value === "skip_node" ? "skip_node" : "stop" })}>
                    <option value="stop">{t("clusterRuns.option.stagedStop")}</option>
                    <option value="skip_node">{t("clusterRuns.option.stagedSkip")}</option>
                  </select>
                </label>
              )}
            </div>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" onClick={onStart} disabled={!!blocked || starting} aria-describedby={blocked ? "cluster-run-start-blocked" : undefined} data-testid="cluster-run-start">
              <PlayCircle aria-hidden="true" />{starting ? t("common.loading") : t(mode === "pretend" ? "clusterRuns.startPretend" : mode === "auto" ? "clusterRuns.startAuto" : "clusterRuns.startConfirm")}
            </Button>
            <Button size="sm" variant="outline" onClick={onClose}>{t("common.cancel")}</Button>
            {blocked && <p id="cluster-run-start-blocked" className="min-w-0 max-w-3xl text-sm text-amber-700 wrap-anywhere dark:text-amber-400" data-testid="cluster-run-start-blocked">{blocked}</p>}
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
          {plan.fixedOrder?.length ? <BusyButton size="sm" variant="ghost" disabled={saving} onAction={() => save(null)}>{t("clusterRuns.fixedOrderClear")}</BusyButton> : null}
        </div>
      )}
      {canOrder && editing && (
        <div className="flex flex-wrap items-center gap-2">
          <input className="min-w-72 rounded-md border bg-background px-2 py-1 text-sm text-foreground" value={value}
            aria-label={t("clusterRuns.fixedOrderLabel")} onChange={(e) => setValue(e.target.value)} data-testid="cluster-run-fixed-order-input" />
          <BusyButton size="sm" disabled={saving} onAction={() => save(value.split(",").map((v) => v.trim()).filter(Boolean))}>{t("common.save")}</BusyButton>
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
