"use client";

import Link from "next/link";
import { Cog, LoaderCircle, RotateCcw, Server, User, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { NodeInstallWindowLine, type NodeInstallWindow } from "@/components/cluster-install-wait";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { REBOOT_TIMES, rebootDate } from "@/components/reboot-choice";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { formatDate, formatDateTime, formatDateTimeMinutes, formatTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { BusyButton } from "@/components/ui/busy-button";

/** A planned reboot until the node has reported after it (GET /nodes/{id}/reboot, fleet `reboot_job`) */
export interface RebootJobState {
  state: "scheduled" | "restarting" | "failed";
  job_id: string;
  restart_at?: string | null;
  error?: string | null;
  /** GET /nodes/{id}/reboot: who planned it - a reboot job, or an installation's reboot choice */
  source?: "reboot" | "installation";
  /** the signed-on user postponed the restart (the agent's report): who, when, how many of how many, the deadline */
  postpone?: RestartPostpone;
  /** the agent's report: the forced time and why (deadline, active_hours, maintenance_window, no_window, grace, back_online) */
  deadline?: string | null;
  deadline_reason?: string | null;
  /** the agent's report: the system refused the restart - when, the error, its code (Win32 / exit code) (the restart stays shown) */
  failed?: RestartFailure;
  /** the agent's report: whether the restart notice reached a signed-on user (none from older agents) */
  notice?: RestartNotice;
}

export interface RestartNotice {
  state: "shown" | "nobody_signed_on" | "disconnected_only" | "helper_failed";
  at: string | null;
}

/**
 * Whether the restart notice reached a user: "Notice not delivered yet - nobody signed on" (warning tone) while it
 * waits for a user, "Notice shown 14:23" (muted) once one saw it. Older agents report nothing: no line.
 */
export function RestartNoticeLine({ notice }: { notice: RestartNotice }) {
  const { t } = useI18n();
  if (notice.state === "shown") {
    return (
      <span className="text-xs text-muted-foreground" data-testid="restart-notice">
        {t("reboot.notice.shown", { time: formatTime(notice.at, { hour: "2-digit", minute: "2-digit" }) })}
      </span>
    );
  }
  return (
    <span className="text-xs font-medium text-amber-600 dark:text-amber-400" role="status" data-testid="restart-notice">
      {t(`reboot.notice.${notice.state}`)}
    </span>
  );
}

export interface RestartFailure {
  at: string | null;
  error: string;
  code: number | null;
}

/** "Restart failed on PC-01 at 12.12. 17:20: error 1191: ..." - danger tone; the planned restart stays next to it */
export function RestartFailedLine({ failed, hostname }: { failed: RestartFailure; hostname: string }) {
  const { t } = useI18n();
  const time = formatDateTime(failed.at, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  return (
    <span className="text-xs font-medium text-red-600 dark:text-red-400" role="status" data-testid="restart-failed">
      {t("reboot.restartFailed", { name: hostname, time, error: failed.error })}
    </span>
  );
}

const DEADLINE_REASONS = ["active_hours", "maintenance_window", "no_window", "grace", "back_online"];

/** " (after the PC's active hours)" for the node line; "" at the plain deadline */
function useDeadlineWhy() {
  const { t } = useI18n();
  return (reason?: string | null) => reason && DEADLINE_REASONS.includes(reason) ? ` ${t(`reboot.deadlineWhy.${reason}`)}` : "";
}

/** A planned restart the user has not postponed: the forced time and why - "At the latest 15.12. 17:00 (after the PC's active hours)" */
export function RestartDeadlineLine({ deadline, reason }: { deadline: string; reason?: string | null }) {
  const { t } = useI18n();
  const why = useDeadlineWhy();
  const short = formatDateTime(deadline, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  return (
    <span className="text-xs text-muted-foreground" data-testid="restart-deadline">
      {t("reboot.deadlineLine", { deadline: short + why(reason) })}
    </span>
  );
}

export interface RestartPostpone {
  by: string | null;
  at: string | null;
  used: number;
  max: number | null;
  deadline: string | null;
  planned_at: string | null;
  /** "Restart later myself": the planned time is dropped, the restart happens at the deadline at the latest */
  left_to_user?: boolean;
}

/**
 * One line for a postponed restart: "Restart postponed by CONTOSO\anna to 01:30 (2 of 3 postpones used, deadline
 * 09.12. 06:00)", or "Restart left to the user by CONTOSO\anna - at the latest 09.12. 06:00"; when it was planned
 * first and when it was postponed as hover text.
 */
export function RestartPostponeLine({ postpone, restartAt, reason }: { postpone: RestartPostpone; restartAt?: string | null; reason?: string | null }) {
  const { t } = useI18n();
  const why = useDeadlineWhy();
  const short = (v: string | null | undefined) => formatDateTime(v, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  const details = [
    postpone.planned_at ? t("reboot.postpone.plannedAt", { time: formatDateTime(postpone.planned_at) }) : null,
    postpone.at ? t("reboot.postpone.postponedAt", { time: formatDateTime(postpone.at) }) : null,
  ].filter(Boolean).join(" · ");
  return (
    <span className="text-xs text-muted-foreground" title={details || undefined} data-testid="restart-postponed">
      {postpone.left_to_user
        ? t(postpone.by ? "reboot.postpone.leftToUser" : "reboot.postpone.leftToUserNoUser", {
          user: postpone.by ?? "", deadline: short(postpone.deadline ?? restartAt) + why(reason),
        })
        : t(postpone.by ? "reboot.postpone.line" : "reboot.postpone.lineNoUser", {
          user: postpone.by ?? "", time: formatTime(restartAt ?? null, { hour: "2-digit", minute: "2-digit" }), used: postpone.used,
          max: postpone.max ?? "-", deadline: short(postpone.deadline) + why(reason),
        })}
    </span>
  );
}

/** A failover cluster node (or one whose cluster state is unknown): Octofleet never restarts it */
export interface ClusterNode {
  state: "member" | "unknown";
  name: string | null;
  nodes: string[];
  s2d: boolean | null;
  error?: string | null;
  /** the cluster's page (/clusters/<id>), when the node's agent reported the cluster's inventory */
  clusterId?: string | null;
}

/** "Cluster node of FS-CLU (S2D) - Octofleet does not restart it; restart it with your cluster procedure" - warning tone */
export function ClusterNodeLine({ cluster }: { cluster: ClusterNode }) {
  const { t } = useI18n();
  const text = cluster.state === "member" && cluster.name
    ? t("reboot.cluster.line", { cluster: cluster.name, s2d: cluster.s2d ? t("reboot.cluster.s2d") : "" })
    : t("reboot.cluster.lineUnknown");
  const nodes = cluster.nodes.length ? ` (${cluster.nodes.join(", ")})` : "";
  const hint = cluster.state === "unknown" && cluster.error ? t("reboot.cluster.unknownHint", { error: cluster.error }) : `${cluster.name ?? ""}${nodes}`;
  return (
    <span className="inline-flex items-start gap-1 text-xs font-medium text-amber-700 dark:text-amber-400" role="status"
      title={hint || undefined} data-testid="cluster-node">
      <Server className="mt-px size-3.5 shrink-0" aria-hidden="true" />
      {cluster.clusterId
        ? <Link href={`/clusters/${cluster.clusterId}`} className="hover:underline" data-testid="cluster-node-link">{text}</Link>
        : text}
    </span>
  );
}

/** GET /nodes/{id}/reboot: the console reboot, and when the node last reported its updates and booted */
export interface NodeRebootStatus {
  reboot: RebootJobState | null;
  /** null, or the failover cluster the node belongs to: no Reboot (the server skips it with cluster_node) */
  cluster?: ClusterNode | null;
  /** a cluster node: installs only in its maintenance windows (which, whether one is open, how many wait) */
  install_window?: NodeInstallWindow | null;
  reported_at?: string | null;
  last_boot_time?: string | null;
}

const REBOOT_POLL_MS = 30_000;
/** while something is pending the lines follow the agent's reports (planned, notice shown, postponed) sooner */
const REBOOT_POLL_PENDING_MS = 15_000;
type RebootPoll = {
  subscribers: Set<(status: NodeRebootStatus) => void>;
  timer?: ReturnType<typeof setTimeout>;
  last?: NodeRebootStatus;
  onVisibility: () => void;
};
const rebootPolls = new Map<string, RebootPoll>();

/** Something the node page's lines follow: a restart is planned (not failed) or a cluster node's install waits for its window */
function rebootPending(s: NodeRebootStatus | null | undefined): boolean {
  return !!s && ((!!s.reboot && s.reboot.state !== "failed")
    || (!!s.cluster && (s.install_window?.waiting ?? 0) > 0));
}

/** The next refresh: 15 s while something is pending, else 30 s; none while the tab is hidden */
function scheduleRebootPoll(nodeId: string, poll: RebootPoll): void {
  clearTimeout(poll.timer);
  poll.timer = undefined;
  if (document.visibilityState !== "visible") return;   // hidden: the tab's return loads at once
  poll.timer = setTimeout(() => {
    poll.timer = undefined;
    if (document.visibilityState === "visible") void loadRebootStatus(nodeId);
  }, rebootPending(poll.last) ? REBOOT_POLL_PENDING_MS : REBOOT_POLL_MS);
}

async function loadRebootStatus(nodeId: string): Promise<void> {
  const poll = rebootPolls.get(nodeId);
  if (!poll) return;
  try {
    const res = await apiClient.get<NodeRebootStatus>(`/nodes/${nodeId}/reboot`, { showErrorToast: false });
    if (res && rebootPolls.get(nodeId) === poll) {
      poll.last = res;
      poll.subscribers.forEach((notify) => notify(res));
    }
  } catch {
    // the next refresh tries again
  } finally {
    if (rebootPolls.get(nodeId) === poll) scheduleRebootPoll(nodeId, poll);
  }
}

/**
 * The node's reboot state (GET /nodes/{id}/reboot) while the page is visible: one request per refresh for all the
 * node's Reboot buttons, status lines and the node page, which reloads its update data when the node reported again.
 * Every 15 s while a restart is planned or a cluster node's install waits (so "Notice shown" or a postpone appears
 * without a reload), else every 30 s.
 * Nothing while the tab is hidden; its return refreshes at once. `reload` asks at once (after a reboot or cancel).
 */
export function useNodeRebootStatus(nodeId: string | undefined, enabled = true) {
  const [status, setStatus] = useState<NodeRebootStatus | null>(null);
  useEffect(() => {
    if (!nodeId || !enabled) return;
    let poll = rebootPolls.get(nodeId);
    if (!poll) {
      const created: RebootPoll = {
        subscribers: new Set(),
        onVisibility: () => {
          if (document.visibilityState === "visible") void loadRebootStatus(nodeId);
          else { clearTimeout(created.timer); created.timer = undefined; }
        },
      };
      rebootPolls.set(nodeId, created);
      document.addEventListener("visibilitychange", created.onVisibility);
      void loadRebootStatus(nodeId);
      poll = created;
    }
    const current = poll;
    current.subscribers.add(setStatus);
    if (current.last) setStatus(current.last);
    return () => {
      current.subscribers.delete(setStatus);
      if (current.subscribers.size === 0) {
        clearTimeout(current.timer);
        document.removeEventListener("visibilitychange", current.onVisibility);
        rebootPolls.delete(nodeId);
      }
    };
  }, [nodeId, enabled]);
  const reload = useCallback(() => (nodeId ? loadRebootStatus(nodeId) : Promise.resolve()), [nodeId]);
  return { status, reload };
}

interface PreviewNode {
  id: string;
  found: boolean;
  hostname?: string;
  os_family?: "windows" | "linux" | null;
  online?: boolean;
  logged_on_users?: { user: string; session: string | null }[] | null;
  running_jobs?: { id: string; name: string; type: string; status: string }[];
  running_job_count?: number;
  sessions?: { terminal: number; screen: number; shell: number };
  reboot?: RebootJobState | null;
  /** a failover cluster node: `blocker` is cluster_node, no job */
  cluster?: ClusterNode | null;
  blocker?: string | null;
}

interface RebootResult {
  jobs: { node: string; hostname: string; job_id: string }[];
  skipped: { node: string; reason: string }[];
}

type When = "now" | "in" | "at";
const MINUTES = [5, 15, 30, 60, 120];
// The server takes reboots up to 7 days ahead
const DAYS = 7;

function defaultAt(): { day: number; minute: number } {
  const d = new Date();
  d.setHours(22, 0, 0, 0);
  return { day: d.getTime() < Date.now() + 5 * 60_000 ? 1 : 0, minute: 22 * 60 };
}

/** What a reboot interrupts on one node (from the preview) */
function warnings(n: PreviewNode): string[] {
  const out: string[] = [];
  if (n.logged_on_users?.length) out.push("users");
  if (n.running_job_count) out.push("jobs");
  if (n.sessions && n.sessions.terminal + n.sessions.screen + n.sessions.shell > 0) out.push("sessions");
  if (n.reboot && n.reboot.state !== "failed") out.push("scheduled");
  return out;
}

/**
 * Reboot one or more nodes (Windows and Linux): names the nodes, warns about logged-on users,
 * unfinished jobs and open terminal/screen/shell sessions, and offers now / in N minutes / at a
 * time with an optional message for the users. Several nodes, or any warning, must be confirmed
 * explicitly. The server creates one `reboot` job per node and audits it.
 */
export function RebootDialog({ nodes, open, onOpenChange, onDone }: {
  nodes: { id: string; hostname: string }[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onDone?: () => void;
}) {
  const { t } = useI18n();
  const [preview, setPreview] = useState<PreviewNode[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [when, setWhen] = useState<When>("now");
  const [minutes, setMinutes] = useState(15);
  const [day, setDay] = useState(() => defaultAt().day);
  const [minute, setMinute] = useState(() => defaultAt().minute);
  const [message, setMessage] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [typedCount, setTypedCount] = useState("");
  const [busy, setBusy] = useState(false);
  const ids = nodes.map((n) => n.id).join(",");

  useEffect(() => {
    if (!open) return;
    setPreview(null); setLoadError(null); setConfirmed(false); setTypedCount(""); setWhen("now"); setMessage("");
    let cancelled = false;
    apiClient.request<{ nodes: PreviewNode[] }>("/nodes/reboot/preview", {
      method: "POST", body: JSON.stringify({ node_ids: ids.split(",") }),
      headers: { "Content-Type": "application/json" }, showErrorToast: false,
    }).then((res) => {
      if (cancelled) return;
      if (res.ok && res.data) setPreview(res.data.nodes);
      else setLoadError(res.error ?? t("reboot.previewFailed"));
    });
    return () => { cancelled = true; };
  }, [open, ids, t]);

  const at = rebootDate(day, minute);
  const atInvalid = when === "at" && (at.getTime() < Date.now() + 60_000 || at.getTime() > Date.now() + DAYS * 86_400_000);
  const rebootable = (preview ?? []).filter((n) => n.found && !n.blocker);
  const anyWarning = rebootable.some((n) => warnings(n).length > 0);
  const many = nodes.length > 1;
  const confirmOk = (!anyWarning || confirmed) && (!many || typedCount.trim() === String(rebootable.length));
  const canSubmit = !!preview && rebootable.length > 0 && confirmOk && !atInvalid && !busy && message.length <= 200;

  async function submit() {
    setBusy(true);
    try {
      const body: Record<string, unknown> = { node_ids: rebootable.map((n) => n.id), when, message: message.trim() || null };
      if (when === "in") body.minutes = minutes;
      if (when === "at") body.at = at.toISOString();
      const res = await apiClient.request<RebootResult>("/nodes/reboot", {
        method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" }, showErrorToast: false,
      });
      if (!res.ok || !res.data) {
        toast.error(t("reboot.failed"), { description: res.error ?? undefined });
        return;
      }
      const skipped = res.data.skipped.length;
      (res.data.jobs.length ? toast.success : toast.warning)(t("reboot.started", { count: res.data.jobs.length }),
        { description: skipped ? t("reboot.skipped", { count: skipped }) : undefined });
      onOpenChange(false);
      onDone?.();
    } finally {
      setBusy(false);
    }
  }

  const title = many ? t("reboot.titleMany", { count: nodes.length }) : t("reboot.titleOne", { name: nodes[0]?.hostname ?? "" });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><RotateCcw className="h-5 w-5" aria-hidden="true" />{title}</DialogTitle>
          <DialogDescription>{t("reboot.description")}</DialogDescription>
        </DialogHeader>

        {loadError && <p className="text-sm text-red-500">{loadError}</p>}
        {!preview && !loadError && <p className="text-sm text-muted-foreground flex items-center gap-2"><LoaderCircle className="h-4 w-4 animate-spin" aria-hidden="true" />{t("reboot.checking")}</p>}
        {preview && (
          <ul className="space-y-2 text-sm" data-testid="reboot-nodes">
            {preview.map((n) => {
              const name = n.hostname ?? nodes.find((x) => x.id === n.id)?.hostname ?? n.id;
              const sessions = n.sessions ? n.sessions.terminal + n.sessions.screen + n.sessions.shell : 0;
              return (
                <li key={n.id} className="rounded border px-3 py-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-base font-semibold">{name}</span>
                    {n.os_family && <Badge variant="outline">{n.os_family === "windows" ? "Windows" : "Linux"}{/* i18n-ignore */}</Badge>}
                    {n.found && !n.online && <Badge variant="outline" className="text-muted-foreground">{t("reboot.offline")}</Badge>}
                    {n.blocker && <Badge variant="destructive">{t(`reboot.blocker.${n.blocker}`)}</Badge>}
                    {!n.found && <Badge variant="destructive">{t("reboot.notFound")}</Badge>}
                  </div>
                  {n.cluster && <div className="mt-1"><ClusterNodeLine cluster={n.cluster} /></div>}
                  {n.found && !n.blocker && (
                    <ul className="mt-1 space-y-0.5 text-xs">
                      <li className={n.logged_on_users?.length ? "text-amber-500" : "text-muted-foreground"}>
                        <User className="inline h-3 w-3 mr-1 align-[-1px]" aria-hidden="true" />{n.logged_on_users == null ? t("reboot.usersUnknown")
                          : n.logged_on_users.length === 0 ? t("reboot.usersNone")
                          : t("reboot.users", { users: n.logged_on_users.map((u) => u.session ? `${u.user} (${u.session})` : u.user).join(", ") })}
                      </li>
                      <li className={n.running_job_count ? "text-amber-500" : "text-muted-foreground"}>
                        <Cog className="inline h-3 w-3 mr-1 align-[-1px]" aria-hidden="true" />{n.running_job_count ? (
                          <>
                            {t("reboot.jobs", { count: n.running_job_count })}{" "}
                            {(n.running_jobs ?? []).slice(0, 3).map((j, i) => (
                              <span key={j.id}>{i > 0 && ", "}<Link className="underline" href={`/jobs/${j.id}`}>{j.name}</Link></span>
                            ))}
                          </>
                        ) : t("reboot.jobsNone")}
                      </li>
                      <li className={sessions ? "text-amber-500" : "text-muted-foreground"}>
                        &gt;_ {sessions ? t("reboot.sessions", { terminal: n.sessions!.terminal, screen: n.sessions!.screen, shell: n.sessions!.shell })
                          : t("reboot.sessionsNone")}
                      </li>
                      {n.reboot && n.reboot.state !== "failed" && (
                        <li className="text-amber-500"><RotateCcw className="inline h-3 w-3 mr-1 align-[-1px]" aria-hidden="true" />{t("reboot.alreadyScheduled", { time: n.reboot.restart_at ? formatDateTime(n.reboot.restart_at) : "?" })}</li>
                      )}
                    </ul>
                  )}
                </li>
              );
            })}
          </ul>
        )}

        <fieldset className="space-y-2 text-sm">
          <legend className="mb-1 font-medium">{t("reboot.when")}</legend>
          <label className="flex items-center gap-2">
            <input type="radio" name="reboot-when" checked={when === "now"} onChange={() => setWhen("now")} />
            {t("reboot.now")}
          </label>
          <label className="flex flex-wrap items-center gap-2">
            <input type="radio" name="reboot-when" checked={when === "in"} onChange={() => setWhen("in")} />
            {t("reboot.inMinutesLabel")}
            <select value={minutes} onChange={(e) => { setMinutes(Number(e.target.value)); setWhen("in"); }}
              aria-label={t("reboot.inMinutesLabel")} className="rounded border border-border bg-muted px-2 py-1 text-foreground">
              {MINUTES.map((m) => <option key={m} value={m}>{t("reboot.minutes", { count: m })}</option>)}
            </select>
          </label>
          <label className="flex flex-wrap items-center gap-2">
            <input type="radio" name="reboot-when" checked={when === "at"} onChange={() => setWhen("at")} />
            {t("reboot.atLabel")}
            <select value={day} onChange={(e) => { setDay(Number(e.target.value)); setWhen("at"); }} aria-label={t("nodes.updates.rebootDay")}
              className="rounded border border-border bg-muted px-2 py-1 text-foreground">
              {Array.from({ length: DAYS }, (_, d) => (
                <option key={d} value={d}>
                  {d === 0 ? t("nodes.updates.today") : d === 1 ? t("nodes.updates.tomorrow")
                    : formatDate(rebootDate(d, 0), { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" })}
                </option>
              ))}
            </select>
            <select value={minute} onChange={(e) => { setMinute(Number(e.target.value)); setWhen("at"); }} aria-label={t("nodes.updates.rebootAt")}
              className="rounded border border-border bg-muted px-2 py-1 text-foreground">
              {REBOOT_TIMES.map((m) => <option key={m} value={m}>{formatTime(rebootDate(0, m), { hour: "2-digit", minute: "2-digit" })}</option>)}
            </select>
          </label>
          {atInvalid && <p className="text-xs text-red-400">{t("reboot.atInvalid")}</p>}
        </fieldset>

        <label className="block space-y-1 text-sm">
          <span className="font-medium">{t("reboot.message")}</span>
          <input type="text" value={message} maxLength={200} onChange={(e) => setMessage(e.target.value)}
            placeholder={t("reboot.messagePlaceholder")}
            className="w-full rounded border border-border bg-muted px-2 py-1 text-foreground" />
          <span className="block text-xs text-muted-foreground">{t("reboot.messageHint")}</span>
        </label>

        {anyWarning && (
          <label className="flex items-start gap-2 text-sm text-amber-500">
            <Checkbox checked={confirmed} onCheckedChange={(c) => setConfirmed(c === true)} aria-label={t("reboot.confirmWarnings")} />
            <span>{t("reboot.confirmWarnings")}</span>
          </label>
        )}
        {many && preview && (
          <label className="block space-y-1 text-sm">
            <span>{t("reboot.typeCount", { count: rebootable.length })}</span>
            <input type="text" inputMode="numeric" value={typedCount} onChange={(e) => setTypedCount(e.target.value)}
              aria-label={t("reboot.typeCount", { count: rebootable.length })}
              className="w-24 rounded border border-border bg-muted px-2 py-1 text-foreground" />
          </label>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>{t("common.cancel")}</Button>
          <BusyButton variant="destructive" onAction={submit} disabled={!canSubmit}>
            {busy ? <><LoaderCircle className="animate-spin" aria-hidden="true" />{t("reboot.submitting")}</> : many ? t("reboot.submitMany", { count: rebootable.length }) : t("reboot.submitOne")}
          </BusyButton>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** Cancel reboot: a cancel job for the node (shutdown /a on Windows; on Linux it stops the reboot timer or
 * runs shutdown -c) - withdraws a reboot job's reboot and the one an installation planned alike. */
export function CancelRebootButton({ nodeId, hostname, onDone, compact = false }: {
  nodeId: string;
  hostname: string;
  onDone?: () => void | Promise<void>;
  /** a table row: small ghost button, the node named in its label */
  compact?: boolean;
}) {
  const { t } = useI18n();
  const [cancelling, setCancelling] = useState(false);

  async function cancel() {
    setCancelling(true);
    try {
      const res = await apiClient.request<RebootResult>("/nodes/reboot", {
        method: "POST", body: JSON.stringify({ node_ids: [nodeId], action: "cancel" }),
        headers: { "Content-Type": "application/json" }, showErrorToast: false,
      });
      if (res.ok && res.data?.jobs.length) toast.success(t("reboot.cancelSent", { name: hostname }));
      else toast.error(t("reboot.cancelFailed"), { description: res.error ?? res.data?.skipped[0]?.reason });
      await loadRebootStatus(nodeId);
      await onDone?.();
    } finally {
      setCancelling(false);
    }
  }

  const icon = cancelling ? <LoaderCircle className="animate-spin" aria-hidden="true" /> : <X aria-hidden="true" />;
  if (compact) {
    return (
      <BusyButton size="sm" variant="ghost" className="h-6 px-2" onAction={cancel} disabled={cancelling}
        aria-label={t("reboot.cancelRow", { name: hostname })} title={t("reboot.cancelRow", { name: hostname })}>
        {icon}{t("reboot.cancel")}
      </BusyButton>
    );
  }
  return <BusyButton size="sm" variant="outline" onAction={cancel} disabled={cancelling}>{icon}{t("reboot.cancel")}</BusyButton>;
}

/** A reboot is planned (not failed): Cancel reboot applies */
function planned(state: RebootJobState | null | undefined): state is RebootJobState {
  return !!state && state.state !== "failed";
}

/**
 * The node header's Reboot button: opens the dialog; on a failover cluster node it stays in its place, disabled,
 * with the reason as its tooltip. Hidden without `nodes:reboot`. The planned reboot, the cluster line and the
 * install-window line are status lines of their own (NodeRebootLines), Cancel reboot has its own slot
 * (CancelRebootSlot): nothing here changes width with the node's state.
 */
export function RebootButton({ nodeId, hostname, size = "default", label }: {
  nodeId: string;
  hostname: string;
  size?: "default" | "sm";
  label?: string;
}) {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const allowed = hasPermission("nodes:reboot");
  const [open, setOpen] = useState(false);
  // while a reboot is pending, follow it until the node has reported after it (shared poll)
  const { status, reload: load } = useNodeRebootStatus(nodeId, allowed);

  if (!allowed) return null;

  // a failover cluster node: never restarted by Octofleet - a disabled button with why
  if (status?.cluster) {
    return (
      <span title={t("reboot.cluster.tooltip")} data-testid="reboot-disabled-cluster">
        <Button size={size} variant="outline" disabled aria-disabled="true" className="pointer-events-none">
          <RotateCcw aria-hidden="true" />{label ?? t("reboot.button")}
        </Button>
      </span>
    );
  }
  return (
    <>
      <Button size={size} variant="outline" onClick={() => setOpen(true)}
        className="border-red-500/60 text-red-500 hover:bg-red-500/10">
        <RotateCcw aria-hidden="true" />{label ?? t("reboot.button")}
      </Button>
      <RebootDialog nodes={[{ id: nodeId, hostname }]} open={open} onOpenChange={setOpen} onDone={load} />
    </>
  );
}

/**
 * Cancel reboot in the node header: its place is kept (an invisible, inert copy) while no reboot is planned, so the
 * buttons beside it never move when a plan appears or goes. Hidden without `nodes:reboot`.
 */
export function CancelRebootSlot({ nodeId, hostname }: { nodeId: string; hostname: string }) {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const allowed = hasPermission("nodes:reboot");
  const { status } = useNodeRebootStatus(nodeId, allowed);
  if (!allowed) return null;
  if (planned(status?.reboot)) return <CancelRebootButton nodeId={nodeId} hostname={hostname} />;
  return (
    // narrow screens stack the bar under the name: no kept place there, so the bar stays one row
    <span className="invisible hidden @4xl:inline-flex" aria-hidden="true" inert data-testid="cancel-reboot-slot">
      <Button size="sm" variant="outline" tabIndex={-1}><X aria-hidden="true" />{t("reboot.cancel")}</Button>
    </span>
  );
}

/**
 * The node header's status lines from the reboot state (GET /nodes/{id}/reboot, `nodes:read`): the cluster line (with
 * its link to the cluster page) and the install-window line with Install now (warning tone), a planned reboot with
 * its postpone / deadline / failure, a failed reboot. Under the groups line, never in the action bar. null when there
 * is nothing to say.
 */
export function NodeRebootLines({ nodeId, hostname }: { nodeId: string; hostname: string }) {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const { status, reload } = useNodeRebootStatus(nodeId, hasPermission("nodes:read"));
  const state = status?.reboot ?? null;
  if (!status || (!status.cluster && !state)) return null;
  return (
    <>
      {status.cluster && <div><ClusterNodeLine cluster={status.cluster} /></div>}
      {status.cluster && status.install_window && (
        <div><NodeInstallWindowLine state={status.install_window} nodeId={nodeId} hostname={hostname} onDone={reload} /></div>
      )}
      {planned(state) && (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1" data-testid="reboot-planned">
          <Link href={`/jobs/${state.job_id}`}>
            <Badge variant="outline" className="border-amber-500/50 text-amber-500">
              <RotateCcw className="h-3 w-3" aria-hidden="true" />{state.restart_at
                ? t(state.source === "installation" ? "reboot.state.afterInstallation" : `reboot.state.${state.state}`, { time: formatDateTimeMinutes(state.restart_at) })
                : t("reboot.state.pending")}
            </Badge>
          </Link>
          {state.failed && <RestartFailedLine failed={state.failed} hostname={hostname} />}
          {state.notice && !state.failed && <RestartNoticeLine notice={state.notice} />}
          {state.postpone
            ? <RestartPostponeLine postpone={state.postpone} restartAt={state.restart_at} reason={state.deadline_reason} />
            : state.deadline && <RestartDeadlineLine deadline={state.deadline} reason={state.deadline_reason} />}
        </div>
      )}
      {state?.state === "failed" && (
        <div>
          <Link href={`/jobs/${state.job_id}`} title={state.error ?? undefined}>
            <Badge variant="destructive">{t("reboot.state.failed")}</Badge>
          </Link>
        </div>
      )}
    </>
  );
}
