/** The signed-in person's notices (server: user_notices.py), one shape for every kind: a cluster run they started, a sent alert,
 *  installations that wait for a host key approval. The bell, the popups and the page Notifications show the same list. */
import { approveHref } from "@/components/discovery/host-key-approval";
import { ALERT_EVENTS, alertEventName } from "@/lib/alert-events";
import { apiClient } from "@/lib/api-client";
import { CLUSTER_STEPS } from "@/lib/cluster-runs";
import { countKey } from "@/lib/plural";
import { fieldText, type RunTextLocale, type RunTexts } from "@/lib/run-text";

type T = (k: string, p?: Record<string, string | number>) => string;

interface Entry<K extends string, S extends string, D> {
  id: string; kind: K; state: S; version: string; at: string | null; read: boolean; shown: boolean; data: D;
}
export type RunNotice = Entry<"cluster_run", "waiting" | "held" | "finished" | "stopped" | "failed", { runId: string; clusterId: string;
  cluster: string | null; mode: string; node: string | null; step: string | null; outcome: string | null; reason: string | null; t: RunTexts | null }>;
/** `nodeId`: the node's UUID, null when the alert is about none or the node is gone */
export type AlertNotice = Entry<"alert", "alert", { event: string; message: string | null; nodeId: string | null; node: string | null;
  runId: string | null; clusterId: string | null }>;
export type HostKeyNotice = Entry<"host_key", "waiting", { count: number; jobId: string }>;
export type Notice = RunNotice | AlertNotice | HostKeyNotice;
export type NoticeKind = Notice["kind"];

/** The bell's answer. `until`: the time of its newest entry, what "all read" covers */
export interface Bell { active: boolean; unread: number; until: string | null; notices: Notice[] }

/** Who may see which kind (the server decides; the page asks for nothing it would not get) */
export const NOTICE_PERMISSIONS: Record<NoticeKind, string> = { cluster_run: "inventory:read", alert: "alerts:read", host_key: "discovery:push" };
export const NOTICE_KINDS = Object.keys(NOTICE_PERMISSIONS) as NoticeKind[];

/** It counts until it is done: it cannot be read or removed */
export const waitsForYou = (n: Notice) => n.state === "waiting" || n.state === "held";
export const noticeKey = (n: Notice) => `${n.id}:${n.version}`;
const runHref = (clusterId: string, runId: string) => `/clusters/${clusterId}/runs/${runId}`;

/** The page the entry is about; null: there is none */
export function noticeHref(n: Notice): string | null {
  if (n.kind === "cluster_run") return runHref(n.data.clusterId, n.data.runId);
  if (n.kind === "host_key") return approveHref(n.data.jobId);
  if (n.data.runId && n.data.clusterId) return runHref(n.data.clusterId, n.data.runId);
  return n.data.nodeId ? `/nodes/${n.data.nodeId}` : null;
}

export function noticeTitle(t: T, n: Notice): string {
  if (n.kind === "alert") return alertEventName(t, n.data.event);
  if (n.kind === "host_key") return t(countKey("discovery.hostKey.waiting", n.data.count), { n: n.data.count });
  return t(`notices.clusterRun.${n.state}`, { cluster: n.data.cluster ?? "-" });
}

/** "Drain on NODE1", then why it ended; an alert's own message */
export function noticeText(t: T, locale: RunTextLocale, n: Notice): string | null {
  if (n.kind === "alert") return n.data.message;
  if (n.kind === "host_key") return null;
  const { node, step, reason } = n.data;
  if (step === "restart_ok") return t("notices.clusterRun.restartOk");
  const where = !step ? null : node && !CLUSTER_STEPS.includes(step)
    ? t("notices.clusterRun.stepOn", { step: t(`clusterRuns.step.${step}`), node }) : t(`clusterRuns.step.${step}`);
  const why = reason ? fieldText(locale, n.data, "reason") : null;
  return [where, why].filter(Boolean).join(": ") || t(n.data.outcome === "nothing_to_do" ? "notices.clusterRun.nothingToDo" : "notices.clusterRun.allDone");
}

/** The titles that contain the search in the reader's language, as the server's `names`: it knows no translations */
export function matchingNames(t: T, search: string): string {
  const q = search.trim().toLowerCase();
  if (!q) return "";
  const has = (text: string) => text.toLowerCase().includes(q);
  return [
    ...ALERT_EVENTS.filter((event) => has(alertEventName(t, event))),
    ...["waiting", "held", "finished", "stopped", "failed"].filter((state) => has(t(`notices.clusterRun.${state}`, { cluster: "" }))).map((s) => `run.${s}`),
    ...(has(t("discovery.hostKey.waiting", { n: "" })) ? ["host_key"] : []),
  ].join(",");
}

const CHANGED = "octofleet:notices";
let last = "";

/** A new answer of the server for every open part of the page: the bell and the page Notifications. `changed`: an entry was read or
 *  removed. It may be too old for the bell, whose answer is then the same as before */
export function publishBell(bell: Bell, changed = false): void {
  const text = JSON.stringify(bell);
  if (text === last && !changed) return;
  last = text;
  window.dispatchEvent(new CustomEvent<Bell>(CHANGED, { detail: bell }));
}

export function onBell(listener: (bell: Bell) => void): () => void {
  const handler = (event: Event) => listener((event as CustomEvent<Bell>).detail);
  window.addEventListener(CHANGED, handler);
  return () => window.removeEventListener(CHANGED, handler);
}

/** Each change counts: an answer the server gave before it is no longer true */
let changes = 0;
export const bellChanges = () => changes;

async function change(action: string, body: unknown, quiet = false): Promise<Bell | null> {
  const res = await apiClient.richPost<Bell>(`/notices/${action}`, body, { showErrorToast: !quiet });
  if (!res.ok || !Array.isArray(res.data?.notices)) return null;
  changes++;
  publishBell(res.data, true);
  return res.data;
}

const entries = (notices: Notice[]) => ({ notices: notices.map(({ kind, id, version }) => ({ kind, id, version })) });

/** Clicked or opened. A failure is no news: the entry stays unread */
export const markRead = (...notices: Notice[]) => {
  const open = notices.filter((n) => !n.read && !waitsForYou(n));
  return open.length ? change("read", entries(open), true) : Promise.resolve(null);
};
export const removeNotice = (notice: Notice) => change("remove", entries([notice]));
export const markAllRead = (until: string) => change("read-all", { until });
export const runOpened = (run: string) => change("opened", { run }, true);

const OLD_LIST = "octofleet-read-alerts";
const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

/** Up to now each browser kept its own list of what was read (alert ids and "<run>:<version>"): handed to the server once,
 *  then gone. null: there is none (any more), or the server did not take it - then it is tried again */
export async function handOverOldList(): Promise<Bell | null> {
  const stored = localStorage.getItem(OLD_LIST);
  if (stored === null) return null;
  let keys: unknown = [];
  try { keys = JSON.parse(stored); } catch { /* not a list: nothing to hand over */ }
  const notices = (Array.isArray(keys) ? keys : []).filter((key): key is string => typeof key === "string").flatMap((key) => {
    const at = key.indexOf(":");
    const id = at < 0 ? key : key.slice(0, at);
    if (!UUID.test(id)) return [];
    return [at < 0 ? { kind: "alert", id, version: "1" } : { kind: "cluster_run", id, version: key.slice(at + 1, at + 101) || "-" }];
  }).slice(0, 200);
  const bell = notices.length ? await change("read", { notices }, true) : null;
  if (bell || !notices.length) localStorage.removeItem(OLD_LIST);
  return bell;
}
