/**
 * The Windows agent's patch_install result. The job output is the agent's header line
 * ("=== MAIN COMMAND ===") followed by one JSON object; pre/post scripts may add lines. Read here for the
 * toast after an installation and for the job page, which show one sentence instead of the JSON.
 */

import { explainCode, type ErrorCodeTable } from "@/lib/error-codes";
import { updateName } from "@/lib/update-tables";

/** postponed: waits for a restart (the Microsoft Update part of a job with both lists; a SQL Server update while Windows
 *  waits for a restart); not_started: Windows never started it - an update before it in the same installation failed */
export type PatchOutcomeKind = "installed" | "failed" | "already_installed" | "replaced" | "not_offered" | "postponed" | "not_started"
  /** the job's cancel stopped it before this update (the agent stops between Windows Update steps) */
  | "cancelled";

export interface PatchInstallResult {
  installed: string[];
  failed: string[];
  rebootRequired: boolean;
  error: string | null;
  note: string | null;
  /** Per KB: what happened (agents from 0.9.50; derived from installed/failed for older ones) */
  outcomes: Record<string, { outcome: PatchOutcomeKind; replacedBy: string | null; date: string | null }>;
  /** Per failed KB: Windows' HRESULT and hint, Windows' own message for the code (`hresultText`, agents with error
   *  texts); `notStarted`: the installer's result code 0 (never started) */
  details: Record<string, { hresult: string | null; hint: string | null; hresultText?: string | null; notStarted?: boolean }>;
  /** Titles of requested updates without a KB ("UPDATE-..." keys; agents from 0.9.51) */
  titles: Record<string, string>;
}

const KINDS: PatchOutcomeKind[] = ["installed", "failed", "already_installed", "replaced", "not_offered", "postponed", "not_started", "cancelled"];

/** "0x00000000" says nothing: no code */
function code(value: string | null | undefined): string | null {
  return value && !/^0x0+$/i.test(value) ? value : null;
}

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string" && v.length > 0) : [];
}

function text(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

/** The result object of a patch_install output: the last line that parses as a JSON object; null if none */
export function parsePatchResult(output?: string | null): PatchInstallResult | null {
  if (!output) return null;
  const lines = output.trim().split(/\r?\n/).reverse();
  for (const raw of lines) {
    const line = raw.trim();
    if (!line.startsWith("{")) continue;
    let value: unknown;
    try {
      value = JSON.parse(line);
    } catch {
      continue;
    }
    if (!value || typeof value !== "object" || Array.isArray(value)) continue;
    const r = value as Record<string, unknown>;
    if (!("installed" in r) && !("failed" in r) && !("outcomes" in r)) continue;
    const installed = strings(r.installed), failed = strings(r.failed);
    const outcomes: PatchInstallResult["outcomes"] = {};
    for (const kb of installed) outcomes[kb] = { outcome: "installed", replacedBy: null, date: null };
    for (const kb of failed) outcomes[kb] = { outcome: "failed", replacedBy: null, date: null };
    if (r.outcomes && typeof r.outcomes === "object" && !Array.isArray(r.outcomes)) {
      for (const [kb, o] of Object.entries(r.outcomes as Record<string, unknown>)) {
        const entry = o as Record<string, unknown> | null;
        const kind = entry?.outcome as PatchOutcomeKind;
        if (!entry || !KINDS.includes(kind)) continue;
        outcomes[kb] = { outcome: kind, replacedBy: text(entry.replaced_by), date: text(entry.date) };
      }
    }
    const details: PatchInstallResult["details"] = {};
    if (r.details && typeof r.details === "object" && !Array.isArray(r.details)) {
      for (const [kb, d] of Object.entries(r.details as Record<string, unknown>)) {
        const entry = d as Record<string, unknown> | null;
        if (entry) details[kb] = { hresult: text(entry.hresult), hint: text(entry.hint), hresultText: text(entry.hresult_text),
          notStarted: entry.source === "installer" && entry.result_code === 0 };
      }
    }
    // agents before not_started send a never-started update as failed with the installer's result code 0
    for (const [kb, o] of Object.entries(outcomes)) {
      if (o.outcome === "failed" && details[kb]?.notStarted) outcomes[kb] = { ...o, outcome: "not_started" };
    }
    const titles: PatchInstallResult["titles"] = {};
    if (r.titles && typeof r.titles === "object" && !Array.isArray(r.titles)) {
      for (const [kb, title] of Object.entries(r.titles as Record<string, unknown>)) {
        if (text(title)) titles[kb] = title as string;
      }
    }
    return { installed, failed, rebootRequired: r.reboot_required === true, error: text(r.error), note: text(r.note), outcomes, details, titles };
  }
  return null;
}

type T = (key: string, params?: Record<string, string | number>) => string;

/**
 * One readable sentence, e.g. "3 updates installed: KB5007651, KB890830, KB2267602 - no reboot needed",
 * "KB5130001 replaced by KB5132061; KB890830 already installed", failures with Windows' code and hint.
 * An update without a KB is named by its title (the result's titles, else `titles` - e.g. the node's
 * update list), its key only when no title is known.
 * `rebootText` says what happens about a required reboot (the chosen reboot policy). A failure's reason: the
 * agent's hint, else what the code means (`codes`, the server's table; Windows' own text for codes it lacks).
 */
export function patchResultSentence(result: PatchInstallResult, t: T, rebootText?: string,
  titles?: Record<string, string | null | undefined>, codes: ErrorCodeTable | null = null): string {
  const name = (kb: string) => updateName(kb, { ...titles, ...result.titles });
  const by = (kind: PatchOutcomeKind) => Object.entries(result.outcomes).filter(([, o]) => o.outcome === kind).map(([kb, o]) => [name(kb), o] as const);
  const parts: string[] = [];
  const installed = by("installed").map(([kb]) => kb);
  if (installed.length === 1) parts.push(t("nodes.updates.result.installedOne", { list: installed[0] }));
  else if (installed.length > 1) parts.push(t("nodes.updates.result.installedMany", { count: installed.length, list: installed.join(", ") }));
  const already = by("already_installed").map(([kb]) => kb);
  if (already.length) parts.push(t("nodes.updates.result.already", { list: already.join(", ") }));
  for (const [kb, o] of by("replaced")) {
    parts.push(o.replacedBy ? t("nodes.updates.result.replaced", { kb, by: name(o.replacedBy) }) : t("nodes.updates.result.replacedUnknown", { kb }));
  }
  const gone = by("not_offered").map(([kb]) => kb);
  if (gone.length) parts.push(t("nodes.updates.result.notOffered", { list: gone.join(", ") }));
  const postponed = by("postponed").map(([kb]) => kb);
  if (postponed.length) parts.push(t("nodes.updates.result.postponed", { list: postponed.join(", ") }));
  const failedKeys = Object.entries(result.outcomes).filter(([, o]) => o.outcome === "failed").map(([key]) => key);
  for (const key of failedKeys) {
    const d = result.details[key];
    const kb = name(key);
    const hresult = code(d?.hresult);
    const hint = d?.hint ?? explainCode(codes, hresult, t, d?.hresultText)?.text ?? null;
    parts.push(hint
      ? (hresult ? t("nodes.updates.result.failedHint", { kb, code: hresult, hint }) : t("nodes.updates.result.failedReason", { kb, hint }))
      : hresult ? t("nodes.updates.result.failedCode", { kb, code: hresult }) : t("nodes.updates.result.failed", { kb }));
  }
  // never started: Windows stopped the installation at a failed update before them
  const notStarted = by("not_started").map(([kb]) => kb);
  if (notStarted.length) parts.push(failedKeys.length === 1
    ? t("nodes.updates.result.notStartedAfter", { list: notStarted.join(", "), kb: name(failedKeys[0]) })
    : t("nodes.updates.result.notStarted", { list: notStarted.join(", ") }));
  const cancelled = by("cancelled").map(([kb]) => kb);
  if (cancelled.length) parts.push(t("nodes.updates.result.cancelledList", { list: cancelled.join(", ") }));
  if (!parts.length) parts.push(result.error ?? t("nodes.updates.result.nothing"));
  const reboot = result.rebootRequired ? (rebootText ?? t("nodes.updates.result.rebootRequired")) : t("nodes.updates.result.noReboot");
  return `${parts.join("; ")} - ${reboot}`;
}
