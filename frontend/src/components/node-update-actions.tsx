"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { Download, Loader2, Search } from "lucide-react";
import Link from "next/link";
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
import { apiClient } from "@/lib/api-client";
import { formatDateTime, formatTime } from "@/lib/format";
import { jobToast, type JobToastKind } from "@/lib/job-toast";
import { useI18n } from "@/lib/i18n-context";
import { runNodeJob, type NodeJobResult } from "@/lib/node-jobs";
import { RebootChoice, useRebootChoice } from "@/components/reboot-choice";
import { updateName, type RebootBehavior } from "@/lib/update-tables";
import { parsePatchResult, patchResultSentence } from "@/lib/patch-result";
import { cachedErrorCodes, useErrorCodes } from "@/lib/error-codes";
import { BusyButton } from "@/components/ui/busy-button";

/** An update search or installation of the node that has not finished (GET /patches/open-jobs/{node}) */
export interface OpenUpdateJob {
  job_id: string;
  instance_id: string;
  command_type: "patch_install" | "patch_scan";
  /** pending: the agent has not fetched it yet, queued: fetched, running: started */
  status: "pending" | "queued" | "running";
  /** patch_install: all updates (Linux "all"), else the packages / KB IDs in `items` */
  all: boolean;
  items: string[];
}

/** Updates ticked in the "Not offered by WSUS" block (the comparison search): "Install selected" counts them with the
 *  list's; installed from Microsoft Update on this node only - alone, or with the list's in one job */
export interface MicrosoftUpdatePicks {
  /** The ticked updates that can be installed (they have an update ID) */
  selected: string[];
  /** Microsoft Update's ID per picked KB: the agent selects by it, the server accepts only its comparison's IDs */
  updateIds: Record<string, string>;
  titles: Record<string, string>;
  rebootBehavior: Record<string, RebootBehavior>;
  approvedIds: string[];
  /** The comparison was made with "Ignore the Windows Update policy": the installation ignores the access policy too (the server
   *  passes it on; the dialog says so) */
  policyOverridden: boolean;
  /** The node's agent installs from Microsoft Update (round 3) */
  supported: boolean;
  /** ... and the updates of both lists in one job; else ticks in both lists cannot be installed together */
  combined: boolean;
}

/** How often the open update jobs are read again while the page is visible: the node page's interval */
const OPEN_JOBS_POLL_MS = 30_000;

/**
 * The node's unfinished update searches and installations, from the server: they keep the buttons on
 * *Installing...* after a reload, in another browser tab and for another user. Read when `enabled`
 * (the Updates tab is open), on `refreshKey`, when the page becomes visible and every 30 s while it is;
 * undefined while unknown.
 */
export function useOpenUpdateJobs(nodeUuid: string | undefined, enabled: boolean, refreshKey = 0): OpenUpdateJob[] | undefined {
  const [jobs, setJobs] = useState<{ node: string; jobs: OpenUpdateJob[] } | null>(null);
  useEffect(() => {
    if (!nodeUuid || !enabled) return;
    let active = true;
    const read = () => {
      if (document.visibilityState !== "visible") return;
      apiClient.get<{ jobs?: OpenUpdateJob[] }>(`/patches/open-jobs/${encodeURIComponent(nodeUuid)}`, { showErrorToast: false })
        .then((d) => { if (active && d) setJobs({ node: nodeUuid, jobs: d.jobs ?? [] }); })
        .catch(() => {});
    };
    read();
    const timer = setInterval(read, OPEN_JOBS_POLL_MS);
    document.addEventListener("visibilitychange", read);
    return () => { active = false; clearInterval(timer); document.removeEventListener("visibilitychange", read); };
  }, [nodeUuid, enabled, refreshKey]);
  return jobs && jobs.node === nodeUuid ? jobs.jobs : undefined;
}

/** What the node's open installations install: per update ID (package name / KB ID), or all of them */
export function installingUpdates(jobs: OpenUpdateJob[] | undefined): { all: boolean; items: Set<string> } {
  const installs = (jobs ?? []).filter((j) => j.command_type === "patch_install");
  return { all: installs.some((j) => j.all), items: new Set(installs.flatMap((j) => j.items)) };
}

// How long the page waits for the agent. timeoutSeconds is the agent's limit, sent as the payload's
// timeout (POST /jobs keeps the job's default of 300 s). Windows: the update search has its own
// 20-minute limit, an installation 30 minutes; then the agent searches again.
const LIMITS = {
  linux: { scan: { timeoutSeconds: 900, waitMs: 10 * 60_000 }, install: { timeoutSeconds: 3600, waitMs: 65 * 60_000 } },
  // Windows: after 30 minutes the job reports a still running installation (it is never stopped)
  windows: { scan: { timeoutSeconds: 1500, waitMs: 25 * 60_000 }, install: { timeoutSeconds: 1800, waitMs: 35 * 60_000 } },
};
// "Also search Microsoft Update": the normal search (up to 20 min) and the comparison in what is left of 45 min
const COMPARE_LIMITS = { timeoutSeconds: 2700, waitMs: 46 * 60_000 };

type Os = "linux" | "windows";
/** The last lines of a job's output, for a toast */
// Lines of the Linux agent's installation result shown in the toast (the rest is the package manager's output)
const RESULT_LINES = ["Installed updates:", "Not installed:", "Reboot", "Update search afterwards:"];

/** The agent's restart line in the popup as a clock time: "Reboot in one minute" (Windows and Linux restart a minute
 *  after the installation) or "Reboot in 5 min" -> "Restarting at 22:26". `now`: when the job's end was seen. */
export function restartLine(line: string, now: Date, at: (date: Date) => string): string | null {
  const one = /^Reboot in one minute\b/i.test(line);
  const minutes = one ? 1 : Number(/^Reboot in (\d+) min\b/i.exec(line)?.[1] ?? NaN);
  return Number.isFinite(minutes) ? at(new Date(now.getTime() + minutes * 60_000)) : null;
}

function tail(text?: string, lines = 4): string | undefined {
  return text?.trim().split("\n").slice(-lines).join("\n") || undefined;
}

/**
 * "Search for updates" (patch_scan) and "Install updates" (patch_install, after a confirmation) for
 * a node, Linux or Windows.
 * - Linux: the packages in `selected`, or all available updates (`{"all": true}`).
 * - Windows: the KB IDs in `selected`, or all of `allIds`.
 * The confirmation asks what happens when an update needs a reboot (no reboot, at a set time, in one
 * minute) - on both systems.
 * Windows: "all" leaves out Defender signature updates (`allIds` does not hold them; Defender updates
 * them itself several times a day) and says so; with a list older than 6 h (`staleSearch`) the agent
 * searches first and installs then, in the same job (`search_first`); `updateIds` (Windows Update's
 * IDs) let the agent tell an update a newer one replaced meanwhile.
 * `onChanged` reloads the node's data once the agent has answered.
 */
export function UpdateActions({ os, nodeUuid, nodeName, updateCount, packageManager, selected, allIds = [], rebootBehavior = {},
  rebootPending = false, approvedIds, canApprove = false, updateIds = {}, titles = {}, staleSearch = false, definitionCount = 0,
  driverIds = [], driversExcluded = false, searchBlocked = false, accessPolicy = false, wsusSource = false, muSearchSupported = false, installIgnoreSupported = false, openJobs, onJobCreated, onChanged,
  microsoftUpdate }: {
  os: Os;
  nodeUuid: string | undefined;
  /** The node's name: the result popup names it (it can outlive this page) */
  nodeName?: string;
  updateCount: number;
  packageManager?: string;
  selected: string[];
  /** All available updates (KB IDs / package names): "Install updates" without a selection */
  allIds?: string[];
  /** Per update: whether installing it needs a reboot (Windows reports it; Linux: from the name) */
  rebootBehavior?: Record<string, RebootBehavior>;
  /** A reboot is already pending on the node */
  rebootPending?: boolean;
  /** The updates approved for installation (Windows: by the patch catalog, Linux: by the approval
   * rules); undefined while unknown - then the server decides alone */
  approvedIds?: string[];
  /** The user may approve (packages:write): unapproved updates can be approved for this node only */
  canApprove?: boolean;
  /** Windows: Windows Update's ID per KB (from the update search) */
  updateIds?: Record<string, string>;
  /** Windows: titles per key - updates without a KB ("UPDATE-...") are named by their title in texts */
  titles?: Record<string, string>;
  /** Windows: the update list is older than 6 h - the installation searches first */
  staleSearch?: boolean;
  /** Windows: Defender signature updates on the list, not part of "all" */
  definitionCount?: number;
  /** Windows: the KB keys of the listed drivers */
  driverIds?: string[];
  /** Windows: drivers are excluded for the node (its setting or a client policy): the search offers "Include
   *  drivers this time", and installing a selected driver asks for it (`include_drivers`) */
  driversExcluded?: boolean;
  /** Windows: the last search was blocked by policy (no WSUS, access to Windows Update turned off) - a
   *  search with drivers cannot override that */
  searchBlocked?: boolean;
  /** Windows: "Turn off access to all Windows Update features" is set on the node (its last search was blocked,
   *  pinned to WSUS or made despite it) - the search offers "Ignore the Windows Update policy (this search only)"
   *  (`ignore_access_policy`), which also makes the driver and Microsoft Update options usable */
  accessPolicy?: boolean;
  /** Windows: the node gets its updates from WSUS - the search offers "Also search Microsoft Update (ignores
   *  WSUS)" for this one search (`compare_microsoft_update`) */
  wsusSource?: boolean;
  /** Windows: the node's agent searches Microsoft Update on request and can ignore the policy for one search
   *  (GET /patches/available `agent.mu_search`). False: both options are disabled - "needs a newer agent" -
   *  because an older agent ignores them and would search WSUS only, without a word */
  muSearchSupported?: boolean;
  /** Windows: the node's agent can ignore the policy for a manual installation too (`agent.install_ignore_policy`);
   *  without, an installation keeps respecting it */
  installIgnoreSupported?: boolean;
  /** The node's unfinished update searches and installations (useOpenUpdateJobs): the buttons show them
   *  whoever started them; undefined while unknown */
  openJobs?: OpenUpdateJob[];
  /** A job was created here: read the open jobs again, so the link to it shows at once */
  onJobCreated?: () => void;
  onChanged: () => void | Promise<void>;
  /** Windows: updates picked from the Microsoft Update search - the same dialog installs them from Microsoft Update
   *  on this node only (`source: "microsoft_update"`, with their update IDs) */
  microsoftUpdate?: MicrosoftUpdatePicks;
}) {
  const { t } = useI18n();
  useErrorCodes(); // loads what Windows' codes mean for the toast after an installation
  // The job this page started and waits for; the server's open jobs (openJobs) say the same after a
  // reload, in another tab or for another user
  const [running, setRunning] = useState<"scan" | "install" | null>(null);
  // "Include drivers this time": this one search lists drivers although the setting or a policy excludes them
  const [withDrivers, setWithDrivers] = useState(false);
  // "Also search Microsoft Update (ignores WSUS)": off by default, for this one search only
  const [compareMu, setCompareMu] = useState(false);
  // "Ignore the Windows Update policy (this search only)": off by default, for this one search only
  // "Ignore the Windows Update policy (this search or installation)": for the next search or installation only. On by
  // default without WSUS, where the policy blocks every search and installation: a search or installation started
  // here by hand is meant (user 2026-12-11); scheduled ones keep respecting the policy
  const [ignoreChoice, setIgnorePolicy] = useState<boolean | null>(null);
  const ignorePolicy = ignoreChoice ?? (accessPolicy && !wsusSource);
  const anyway = os === "windows" && accessPolicy && ignorePolicy && muSearchSupported;
  // what the access policy still blocks for the next search: everything without WSUS, Microsoft Update with it
  const blockedNow = searchBlocked && !anyway;
  const muBlocked = accessPolicy && !anyway;
  const openInstall = openJobs?.find((j) => j.command_type === "patch_install");
  const openScan = openJobs?.find((j) => j.command_type === "patch_scan");
  const busy = running ?? (openInstall ? "install" : openScan ? "scan" : null);
  const busyJob = busy === "install" ? openInstall : busy === "scan" ? openScan : undefined;
  // An open job ended that this page does not wait for (started elsewhere, or before a reload): reload
  // the node's update data, as after a run of this page
  const openSeen = useRef<string | null>(null);
  // the run of this page ended: it reloads the data itself (run), the open job's end is not a second reason
  const ownRunEnded = useRef(false);
  const openKey = openJobs?.map((j) => j.instance_id).sort().join(",");
  useEffect(() => {
    if (openKey === undefined) return;
    const previous = openSeen.current;
    openSeen.current = openKey;
    const ended = !!previous && previous.split(",").some((id) => !openKey.split(",").includes(id));
    if (ended && running === null && !ownRunEnded.current) void onChanged();
    if (ended) ownRunEnded.current = false;
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openKey]);
  // The packages / KB IDs to install, fixed when the confirmation opens; [] = all updates
  const [confirming, setConfirming] = useState<string[] | null>(null);
  // ... and the updates ticked in the "Not offered by WSUS" block (microsoftUpdate), fixed with them: installed from
  // Microsoft Update - alone (only those ticked) or after the list's in the same job (both ticked)
  const [confirmingMu, setConfirmingMu] = useState<string[]>([]);
  const muPicks = os === "windows" && microsoftUpdate?.supported ? microsoftUpdate.selected : [];
  // ticks in both lists need an agent that installs both in one job
  const mixBlocked = selected.length > 0 && muPicks.length > 0 && !microsoftUpdate?.combined;
  const muItems = os === "windows" && microsoftUpdate ? confirmingMu : [];
  /** Only Microsoft Update updates in the open confirmation: the round-3 installation (`mu`: their data) */
  const mu = muItems.length > 0 && !confirming?.length ? microsoftUpdate : undefined;
  function closeConfirm() {
    setConfirming(null);
    setConfirmingMu([]);
  }
  const reboot = useRebootChoice();
  // The latest one-node approval and its installation (reloaded after each run); set at once when
  // this page starts one, so the line says it before the agent answers
  const [approvalKey, setApprovalKey] = useState(0);
  const nodeApproval = useNodeApproval(nodeUuid, approvalKey);
  const [approvedNow, setApprovedNow] = useState<{ at: Date; ids: string[] } | null>(null);

  /** What the dialog says about a reboot for these updates, and whether it offers the reboot choice */
  function rebootOutlook(items: string[], muList: string[] = []) {
    const ids = items.length || muList.length ? [...items, ...muList] : allIds;
    const fromMu = (id: string) => muList.includes(id) && !!microsoftUpdate;
    const names = { ...titles, ...(muList.length && microsoftUpdate ? microsoftUpdate.titles : {}) };
    const by = (b: RebootBehavior) => ids.filter((id) => ((fromMu(id) ? microsoftUpdate!.rebootBehavior : rebootBehavior)[id] ?? "unknown") === b);
    const always = by("always"), can = by("can"), unknown = by("unknown");
    const kind = always.length ? "needed" : can.length ? "maybe" : unknown.length ? "unknown" : "none";
    const named = kind === "needed" ? always : kind === "maybe" ? can : [];
    const list = named.map((id) => updateName(id, names)).join(", ");
    // One update: "This update needs a reboot", not "These updates"
    const one = kind === "none" ? ids.length === 1 : named.length === 1;
    return { kind, list, one, offer: rebootPending || kind !== "none" };
  }

  function installData(items: string[], timeout: number, approve = false, muList: string[] = []): Record<string, unknown> {
    // No reboot choice shown (no update needs one, none pending): never reboot
    const kbs = items.length ? items : allIds;
    // from Microsoft Update: the picked KBs with their update IDs; the server checks them against the node's
    // comparison and adds the driver flag and the "Ignore the Windows Update policy" override itself
    const picks = os === "windows" && muList.length ? microsoftUpdate : undefined;
    const muPart = picks ? {
      kb_ids: muList,
      update_ids: Object.fromEntries(muList.filter((kb) => picks.updateIds[kb]).map((kb) => [kb, picks.updateIds[kb]])),
    } : undefined;
    // only Microsoft Update updates: one source (round 3); with the list's: its part of the same job, installed after them
    const target = muPart && !items.length ? { source: "microsoft_update", ...muPart }
      : os === "linux" ? (items.length ? { packages: items } : { all: true }) : {
      kb_ids: kbs,
      update_ids: Object.fromEntries(kbs.filter((kb) => updateIds[kb]).map((kb) => [kb, updateIds[kb]])),
      ...(staleSearch ? { search_first: true } : {}),
      // a driver chosen from an "Include drivers this time" search: installed by its exact update ID although
      // drivers are excluded (one node, by hand)
      ...(driversExcluded && kbs.some((kb) => driverIds.includes(kb)) ? { include_drivers: true } : {}),
      ...(muPart ? { microsoft_update: muPart } : {}),
    };
    return { ...target, ...reboot.payload(rebootOutlook(items, muList).offer), timeout, ...(approve ? { approveForNode: true } : {}) };
  }

  // Approval: what of the updates to install is not approved yet (unknown approval: nothing - the
  // server decides), and where updates are approved
  const approvedSet = approvedIds ? new Set(approvedIds) : null;
  const approved = approvedSet;
  const approvePage = os === "linux" ? "/patches/linux-rules" : "/patches";
  function approvalOf(items: string[], muList: string[] = []) {
    // the list's updates (all of them when none is ticked and nothing from Microsoft Update), then the picked ones
    const ids = items.length || muList.length ? items : allIds;
    const muApproved = new Set(microsoftUpdate?.approvedIds ?? []);
    const unapproved = [...(approvedSet ? ids.filter((id) => !approvedSet.has(id)) : []), ...muList.filter((id) => !muApproved.has(id))];
    const approvedItems = approvedSet ? ids.filter((id) => approvedSet.has(id)) : ids;
    const approvedMu = muList.filter((id) => muApproved.has(id));
    return { unapproved, approvedItems, approvedMu };
  }

  /** A finished job's popup: names the node and links to its Updates tab and to the job */
  function notify(kind: JobToastKind, text: string, jobId?: string, description?: ReactNode, duration?: number) {
    jobToast(t, kind, text, { nodeUuid, nodeName, tab: "updates", jobId }, { description, duration });
  }

  /** The toast text of a finished Windows installation: one sentence from the agent's result object
   *  (the output starts with the agent's header line); the last line of the output without one */
  function windowsSummary(output?: string, fallback?: string, names: Record<string, string> = titles): string | undefined {
    const result = parsePatchResult(output);
    if (!result) return tail(fallback ?? output, 1);
    // the restart as a clock time: a minute after the installation, or the time chosen in this job
    const clock = (date: Date) => formatTime(date, { hour: "2-digit", minute: "2-digit" });
    const rebootText = reboot.policy === "force"
      ? t("nodes.updates.windowsReboot.force", { time: clock(new Date(new Date().getTime() + 60_000)) })
      : reboot.policy === "schedule"
        ? t("nodes.updates.windowsReboot.schedule", { time: formatDateTime(reboot.at, { dateStyle: "short", timeStyle: "short" }) })
        : t("nodes.updates.windowsReboot.no_reboot");
    return patchResultSentence(result, t, rebootText, names, cachedErrorCodes());
  }

  /** The toast of a finished Linux installation: what was really installed. The agent ends with
   * "Installed updates: N of M" and "Not installed: …" (apt holds back phased updates and exits 0);
   * older agents send only the package manager's output. One line per fact. */
  function linuxInstallToast(output?: string, jobId?: string) {
    const count = output?.match(/^Installed updates: (\d+) of (\d+)/m);
    const now = new Date();
    const lines = (output ?? "").split("\n").filter((line) => RESULT_LINES.some((prefix) => line.startsWith(prefix)))
      .map((line) => {
        const time = restartLine(line, now, (date) => formatTime(date, { hour: "2-digit", minute: "2-digit" }));
        return time ? t("nodes.updates.restartingAt", { time }) : line;
      });
    const description = <div className="whitespace-pre-line">{(lines.length ? lines.join("\n") : tail(output, 2)) ?? ""}</div>;
    if (!count) return notify("success", t("nodes.updates.installDone"), jobId, description);
    const installed = Number(count[1]), total = Number(count[2]);
    if (total === 0) notify("info", t("nodes.updates.installNonePending"), jobId, description);
    else if (installed === 0) notify("warning", t("nodes.updates.installNothing", { total }), jobId, description);
    else if (installed < total) notify("warning", t("nodes.updates.installPartial", { installed, total }), jobId, description);
    else notify("success", t(installed === 1 ? "nodes.updates.installDoneCountOne" : "nodes.updates.installDoneCount", { installed }), jobId, description);
  }

  async function run(kind: "scan" | "install", items: string[] = [], approve = false, muList: string[] = []) {
    if (!nodeUuid) return;
    setRunning(kind);
    if (approve) setApprovedNow({ at: new Date(), ids: approvalOf(items, muList).unapproved });
    const names = { ...titles, ...(muList.length && microsoftUpdate ? microsoftUpdate.titles : {}) };
    const muNames = muList.map((kb) => updateName(kb, names)).join(", ");
    const compare = kind === "scan" && os === "windows" && wsusSource && compareMu && !muBlocked && muSearchSupported;
    const drivers = kind === "scan" && os === "windows" && withDrivers && !blockedNow;
    const overridePolicy = anyway && (kind === "scan" || installIgnoreSupported);
    const limits = compare ? COMPARE_LIMITS : LIMITS[os][kind];
    let result: NodeJobResult;
    try {
      result = await runNodeJob(nodeUuid, {
        name: kind === "scan" ? (os === "windows" && (drivers || compare || overridePolicy)
          ? `Search for updates (${[overridePolicy && "despite the Windows Update policy", drivers && "with drivers", compare && "also Microsoft Update"].filter(Boolean).join(", ")})` : "Search for updates")
          // the source per update: the list's (WSUS), then those from Microsoft Update (not approved in WSUS)
          : muList.length && items.length ? `Install updates: ${items.map((kb) => updateName(kb, names)).join(", ")} (WSUS); ${muNames} (from Microsoft Update, not approved in WSUS)`.slice(0, 200)
          : muList.length ? `Install from Microsoft Update: ${muNames}`.slice(0, 200)
          : items.length ? `Install updates${overridePolicy ? " (despite the Windows Update policy)" : ""}: ${items.map((kb) => updateName(kb, titles)).join(", ")}`.slice(0, 200)
          : overridePolicy ? "Install updates (despite the Windows Update policy)" : "Install updates",
        commandType: kind === "scan" ? "patch_scan" : "patch_install",
        commandData: kind === "scan"
          ? { timeout: limits.timeoutSeconds, ...(drivers ? { include_drivers: true } : {}),
              ...(compare ? { compare_microsoft_update: true } : {}), ...(overridePolicy ? { ignore_access_policy: true } : {}) }
          : { ...installData(items, limits.timeoutSeconds, approve, muList),
              // the list's updates (the server sets it for Microsoft Update ones from their comparison)
              ...(overridePolicy && os === "windows" && (items.length > 0 || !muList.length) ? { ignore_access_policy: true } : {}) },
      }, limits.waitMs, onJobCreated);
    } finally {
      setRunning(null);
      if (kind === "scan") { setWithDrivers(false); setCompareMu(false); }
      setIgnorePolicy(null);
      setApprovedNow(null);
      setApprovalKey((k) => k + 1);
      ownRunEnded.current = true;
      onJobCreated?.();
    }
    const jobId = result.jobId;
    if (result.status === "success" && kind === "install" && os === "linux") {
      linuxInstallToast(result.output, jobId);
    } else if (result.status === "success" && kind === "install" && parsePatchResult(result.output)?.installed.length === 0) {
      // Windows had installed or replaced all of them meanwhile: nothing to do, not an error
      notify("info", t("nodes.updates.result.nothingNeeded"), jobId, windowsSummary(result.output, undefined, names));
    } else if (result.status === "success") {
      notify("success", t(kind === "scan" ? "nodes.updates.searchDone" : "nodes.updates.installDone"), jobId,
        kind === "install" ? (os === "windows" ? windowsSummary(result.output, undefined, names) : tail(result.output, 2)) : undefined);
    } else if (result.status === "failed") {
      // one line per message (step, error, inventory) - they ran together without punctuation
      notify("error", t(kind === "scan" ? "nodes.updates.searchFailed" : "nodes.updates.installFailed"), jobId,
        (os === "windows" && kind === "install" ? windowsSummary(result.output, result.detail, names) : tail(result.detail)) ?? undefined);
    } else if (result.status === "refused") {
      notify("error", t(kind === "scan" ? "nodes.updates.searchRefused" : "nodes.updates.installRefused"), undefined, result.detail);
    } else if (result.status === "timeout") {
      notify("warning", t("nodes.updates.timeout"), jobId);
    } else {
      notify("info", t("nodes.updates.notCreated"));
    }
    if (result.status !== "notCreated" && result.status !== "refused") await onChanged();
  }

  const manager = os === "windows" ? "Windows Update" : packageManager ?? "";
  const outlook = rebootOutlook(confirming ?? [], muItems);
  const scheduledInPast = reboot.inPast(outlook.offer);
  // both lists ticked: one job, the dialog lists the two groups
  const bothLists = muItems.length > 0 && !!confirming?.length;
  const count = (confirming?.length ?? 0) + muItems.length || updateCount;
  const approval = approvalOf(confirming ?? [], muItems);
  const confirmTitles = { ...titles, ...(muItems.length && microsoftUpdate ? microsoftUpdate.titles : {}) };
  // Without the approval permission only the approved updates are installed - named explicitly
  const mustApprove = approval.unapproved.length > 0;
  const installItems = mustApprove && !canApprove ? approval.approvedItems : confirming ?? [];
  const installMu = mustApprove && !canApprove ? approval.approvedMu : muItems;
  const installCount = installItems.length + installMu.length;
  // the main button: the ticked updates of both lists (or all of the list's)
  const ticked = selected.length + muPicks.length;
  // The latest approval for this node: while its installation runs, what it approved counts as approved
  // ("3 of 3 approved (2 for this node by ..., 11:48 - installing)"); after a failed one it is named
  // but not counted. Linux entries are "name version", the list's IDs are the names.
  const shownApproval = approvedNow
    ? { by: null as string | null, at: approvedNow.at, status: "running", ids: approvedNow.ids }
    : nodeApproval && ["pending", "queued", "running", "failed"].includes(nodeApproval.status ?? "")
      ? { by: nodeApproval.by, at: new Date(nodeApproval.approved_at), status: nodeApproval.status as string,
          ids: (nodeApproval.updates ?? []).map((u) => (os === "linux" ? u.split(" ")[0] : u)) }
      : null;
  const forNode = shownApproval && shownApproval.status !== "failed"
    ? new Set(shownApproval.ids.filter((id) => allIds.includes(id) && !approved?.has(id))) : new Set<string>();
  const approvedTotal = approved ? allIds.filter((id) => approved.has(id) || forNode.has(id)).length : null;
  const approvalWho = shownApproval && {
    by: shownApproval.by ?? t("nodes.updates.approval.byYou"),
    time: formatTime(shownApproval.at, { hour: "2-digit", minute: "2-digit" }),
    state: t(shownApproval.status === "failed" ? "nodes.updates.approval.stateFailed" : "nodes.updates.approval.stateInstalling"),
  };
  // the options of the next search: drivers where they are excluded, on WSUS (for the Microsoft Update search) and
  // under the access policy; "Ignore the Windows Update policy" under the access policy (in place of the hidden Microsoft Update
  // option without WSUS)
  const driverOption = os === "windows" && (driversExcluded || wsusSource || accessPolicy);
  const searchOptions = os === "windows" && (driverOption || wsusSource || accessPolicy);
  return (
    <div className="flex flex-col items-end gap-1.5">
      <div className="flex flex-wrap items-center justify-end gap-2">
        {approvedTotal !== null && allIds.length > 0 && (
          <span className={`text-xs ${approvedTotal < allIds.length ? "text-amber-500" : "text-muted-foreground"}`}>
            {forNode.size > 0 && approvalWho
              ? t("nodes.updates.approval.summaryWithNode", { approved: approvedTotal, total: allIds.length, forNode: forNode.size, ...approvalWho })
              : t("nodes.updates.approval.summary", { approved: approvedTotal, total: allIds.length })}{" · "}
            {forNode.size === 0 && approvalWho && <>{t("nodes.updates.approval.approvedForNode", approvalWho)}{" · "}</>}
            <Link href={approvePage} className="text-primary hover:underline">
              {t(os === "linux" ? "nodes.updates.approval.rulesLink" : "nodes.updates.approval.catalogLink")}
            </Link>
          </span>
        )}
        <BusyButton variant="outline" size="sm" disabled={!nodeUuid || busy !== null}
          title={t(os === "windows" ? "nodes.updates.searchHintWindows" : "nodes.updates.searchHint")} onAction={() => run("scan")}>
          {busy === "scan" ? <><Loader2 className="animate-spin" aria-hidden="true" />
            {t(openScan?.status === "running" ? "nodes.updates.searchRunning" : "nodes.updates.searching")}</>
            : <><Search aria-hidden="true" />{t("nodes.updates.search")}</>}
        </BusyButton>
        {mixBlocked && (
          <span className="text-xs text-muted-foreground" data-testid="install-both-needs-agent">
            {t("nodes.updates.muInstall.needsAgentBoth")}
          </span>
        )}
        <Button variant="outline" size="sm" data-testid="install-updates"
          disabled={!nodeUuid || busy !== null || (updateCount === 0 && ticked === 0) || mixBlocked}
          title={mixBlocked ? t("nodes.updates.muInstall.needsAgentBothHint")
            : muPicks.length ? t("nodes.updates.muInstall.buttonHint") : undefined}
          onClick={() => { setConfirming([...selected]); setConfirmingMu([...muPicks]); }}>
          {busy === "install" ? <><Loader2 className="animate-spin" aria-hidden="true" />
            {t(openInstall?.status === "running" ? "nodes.updates.installRunning" : "nodes.updates.installing")}</>
            : <><Download aria-hidden="true" />{ticked ? t("nodes.updates.installSelected", { count: ticked })
              : t("nodes.updates.install")}</>}
        </Button>
        {/* the open job, whoever started it: its output and state are on the job page */}
        {busyJob && (
          <Link href={`/jobs/${busyJob.job_id}`} className="text-xs text-primary hover:underline">{t("jobToast.openJob")}</Link>
        )}
      </div>
      {/* options for the next search, on a line of their own so the buttons stay as they were */}
      {searchOptions && (
        <div className="flex flex-wrap items-center justify-end gap-x-4 gap-y-1">
          {os === "windows" && accessPolicy && (
            <label className="flex items-center gap-1.5 text-xs text-muted-foreground" data-testid="search-ignore-policy"
              title={t(muSearchSupported ? "nodes.updates.anyway.hint" : "nodes.updates.anyway.needsAgent")}>
              <Checkbox checked={ignorePolicy && muSearchSupported} disabled={busy !== null || !muSearchSupported}
                onCheckedChange={(checked) => setIgnorePolicy(checked === true)} aria-label={t("nodes.updates.anyway.label")} />
              {t("nodes.updates.anyway.label")}
            </label>
          )}
          {driverOption && (
            <label className="flex items-center gap-1.5 text-xs text-muted-foreground" data-testid="search-with-drivers"
              title={t(blockedNow ? "nodes.updates.drivers.thisTimeBlocked"
                : wsusSource ? "nodes.updates.drivers.thisTimeHintWsus" : "nodes.updates.drivers.thisTimeHint")}>
              <Checkbox checked={withDrivers && !blockedNow} disabled={busy !== null || blockedNow}
                onCheckedChange={(checked) => setWithDrivers(checked === true)} aria-label={t("nodes.updates.drivers.includeThisTime")} />
              {t("nodes.updates.drivers.includeThisTime")}
            </label>
          )}
          {os === "windows" && wsusSource && (
            <label className="flex items-center gap-1.5 text-xs text-muted-foreground" data-testid="search-compare-mu"
              title={t(!muSearchSupported ? "nodes.updates.compare.needsAgent"
                : muBlocked ? "nodes.updates.compare.blockedHint" : "nodes.updates.compare.hint")}>
              <Checkbox checked={compareMu && !muBlocked && muSearchSupported} disabled={busy !== null || muBlocked || !muSearchSupported}
                onCheckedChange={(checked) => setCompareMu(checked === true)} aria-label={t("nodes.updates.compare.label")} />
              {t("nodes.updates.compare.label")}
            </label>
          )}
        </div>
      )}
      <Dialog open={confirming !== null} onOpenChange={(open) => { if (!open) closeConfirm(); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {confirming?.length || muItems.length
                ? t(count === 1 ? "nodes.updates.installSelectedConfirmTitleOne" : "nodes.updates.installSelectedConfirmTitle")
                : t(count === 1 ? "nodes.updates.installConfirmTitleOne" : "nodes.updates.installConfirmTitle")}
            </DialogTitle>
            <DialogDescription>
              {/* from Microsoft Update (picked in "Not offered by WSUS"): said so, not "with Windows Update" */}
              {bothLists
                ? t("nodes.updates.muInstall.confirmTextBoth", { count })
                : os === "windows"
                ? t(mu ? (count === 1 ? "nodes.updates.muInstall.confirmTextOne" : "nodes.updates.muInstall.confirmText")
                  : count === 1 ? "nodes.updates.installConfirmTextWindowsOne" : "nodes.updates.installConfirmTextWindows",
                { count, updates: (mu ? muItems : confirming?.length ? confirming : allIds).map((kb) => updateName(kb, confirmTitles)).join(", ") })
                : confirming?.length
                  ? t(confirming.length === 1 ? "nodes.updates.installSelectedConfirmTextOne" : "nodes.updates.installSelectedConfirmText", { manager, packages: confirming.join(", ") })
                  : t(updateCount === 1 ? "nodes.updates.installConfirmTextOne" : "nodes.updates.installConfirmText", { count: updateCount, manager })}
            </DialogDescription>
          </DialogHeader>
          {/* Whether a reboot is needed - stated in any case; the choice only when it can be */}
          <div className="space-y-1 text-sm">
            {rebootPending && <p className="text-amber-500">{t("nodes.updates.rebootOutlook.pending")}</p>}
            <p className={outlook.kind === "none" ? "text-muted-foreground" : "text-amber-500"}>
              {t(`nodes.updates.rebootOutlook.${outlook.kind}${outlook.one && outlook.kind !== "unknown" ? "One" : ""}`, { items: outlook.list })}
              {os === "linux" && outlook.kind !== "unknown" && ` ${t("nodes.updates.rebootOutlook.estimated")}`}
            </p>
          </div>
          {/* both lists: the two groups, in the order the agent installs them */}
          {bothLists && microsoftUpdate && (
            <div className="space-y-2 text-sm" data-testid="install-groups">
              <div data-testid="install-group-wsus">
                <p className="font-medium">{t("nodes.updates.muInstall.groupWsus", { count: confirming?.length ?? 0 })}</p>
                <p className="text-muted-foreground">{(confirming ?? []).map((kb) => updateName(kb, confirmTitles)).join(", ")}</p>
              </div>
              <div data-testid="install-group-mu">
                <p className="font-medium">{t("nodes.updates.muInstall.groupMu", { count: muItems.length })}</p>
                <p className="text-muted-foreground">{muItems.map((kb) => updateName(kb, confirmTitles)).join(", ")}</p>
              </div>
            </div>
          )}
          {/* from Microsoft Update: one line, the rest on hover */}
          {muItems.length > 0 && microsoftUpdate && (
            <p className="text-sm text-amber-500" role="note" data-testid="mu-install-note"
              title={`${t("nodes.updates.muInstall.dialogHint")}${microsoftUpdate.policyOverridden ? ` ${t("nodes.updates.muInstall.dialogHintAnyway")}` : ""}`}>
              {t(microsoftUpdate.policyOverridden ? "nodes.updates.muInstall.dialogLineAnyway" : "nodes.updates.muInstall.dialogLine")}
            </p>
          )}
          {os === "windows" && !mu && (staleSearch || (!confirming?.length && definitionCount > 0)) && (
            <div className="space-y-1 text-sm text-muted-foreground">
              {staleSearch && <p className="text-amber-500">{t("nodes.updates.searchFirstNote")}</p>}
              {!confirming?.length && definitionCount > 0 && <p>{t(definitionCount === 1 ? "nodes.updates.definitionsLeftOutOne" : "nodes.updates.definitionsLeftOut", { count: definitionCount })}</p>}
            </div>
          )}
          <RebootChoice choice={reboot} offer={outlook.offer} windows={os === "windows"} />
          {/* Not approved yet: approve for this node (who may approve), else only the approved ones */}
          {mustApprove && (
            <div className="space-y-1 text-sm" role="note">
              <p className="text-amber-500">
                {t("nodes.updates.approval.notApproved", { count: approval.unapproved.length,
                  items: approval.unapproved.slice(0, 20).map((kb) => updateName(kb, confirmTitles)).join(", ") + (approval.unapproved.length > 20 ? ", ..." : "") })}
              </p>
              <p className="text-muted-foreground">
                {canApprove ? t("nodes.updates.approval.approveNote")
                  : approval.approvedItems.length ? t(approval.approvedItems.length === 1 ? "nodes.updates.approval.onlyApprovedOne" : "nodes.updates.approval.onlyApproved", { count: approval.approvedItems.length })
                  : t("nodes.updates.approval.noneApproved")}{" "}
                {!canApprove && (
                  <Link href={approvePage} className="text-primary hover:underline">
                    {t(os === "linux" ? "nodes.updates.approval.rulesLink" : "nodes.updates.approval.catalogLink")}
                  </Link>
                )}
              </p>
            </div>
          )}
          <DialogFooter>
            <Button variant="outline" onClick={closeConfirm}>{t("common.cancel")}</Button>
            <Button disabled={scheduledInPast || (mustApprove && !canApprove && installCount === 0)} data-testid="install-confirm"
              onClick={() => { const items = installItems, muList = installMu; closeConfirm(); run("install", items, mustApprove && canApprove, muList); }}>
              {mustApprove && canApprove ? t("nodes.updates.approval.approveAndInstall")
                : mustApprove ? t("nodes.updates.installSelected", { count: installCount })
                : confirming?.length || muItems.length ? t("nodes.updates.installSelected", { count }) : t("nodes.updates.install")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

/** The node's Linux updates the approval rules approve now (package names), reloaded on
 * `refreshKey`; undefined while loading or when the node has no Linux update data. */
export function useLinuxApprovedPackages(nodeUuid: string | undefined, refreshKey = 0): string[] | undefined {
  const [approved, setApproved] = useState<{ node: string; names: string[] } | null>(null);
  useEffect(() => {
    if (!nodeUuid) return;
    let active = true;
    apiClient.get<{ updates?: { name: string; state: string }[] }>(`/patches/linux-approved/${encodeURIComponent(nodeUuid)}`, { showErrorToast: false })
      .then((d) => { if (active && d?.updates) setApproved({ node: nodeUuid, names: d.updates.filter((u) => u.state === "approved").map((u) => u.name) }); })
      .catch(() => {});
    return () => { active = false; };
  }, [nodeUuid, refreshKey]);
  return approved && approved.node === nodeUuid ? approved.names : undefined;
}

interface NodeApproval { approved_at: string; by: string | null; count: number; job_id: string | null; status: string | null;
  /** what it approved: KB IDs (Windows) or "name version" (Linux) */
  updates?: string[] }

/** The node's latest one-node approval and the state of its installation (null: none). */
export function useNodeApproval(nodeUuid: string | undefined, refreshKey = 0): NodeApproval | null {
  const [approval, setApproval] = useState<{ node: string; value: NodeApproval | null } | null>(null);
  useEffect(() => {
    if (!nodeUuid) return;
    let active = true;
    apiClient.get<{ approval: NodeApproval | null }>(`/patches/node-approval/${encodeURIComponent(nodeUuid)}`, { showErrorToast: false })
      .then((d) => { if (active) setApproval({ node: nodeUuid, value: d?.approval ?? null }); })
      .catch(() => {});
    return () => { active = false; };
  }, [nodeUuid, refreshKey]);
  return approval && approval.node === nodeUuid ? approval.value : null;
}
