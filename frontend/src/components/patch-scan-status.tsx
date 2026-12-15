"use client";

import { useEffect, useState } from "react";
import { StateText } from "@/components/ui/facts";
import { apiClient } from "@/lib/api-client";
import { formatDateTime, formatMonth } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";

export interface PatchScan {
  scanned_at: string;
  /** blocked: only automatic searches so far, blocked by policy (no search has run) */
  status: "succeeded" | "partial" | "failed" | "blocked";
  /** The agent's automatic search (start, every 6 h) blocked by "Turn off access to all Windows Update features"
   *  since then; it keeps the last search that ran and is no failed search */
  blocked_at?: string | null;
  blocked_error?: string | null;
  source?: string | null;
  server?: string | null;
  result_code?: number | null;
  error?: string | null;
  duration_seconds?: number | null;
  update_count?: number | null;
  /** Windows: whether a reboot is pending (from the last search); null if unknown */
  reboot_pending?: boolean | null;
  /** Windows: the newest update Microsoft published for the node's release (MSRC) and how far its build is
   *  behind; null for other nodes and releases without MSRC data */
  microsoft?: BehindMicrosoft | null;
  /** Windows: the client policies the search applied (backend scan_policy); `policy_overridden`: made despite
   *  "Turn off access to all Windows Update features" ("Ignore the Windows Update policy") */
  policy?: { policy_overridden?: boolean } | null;
}

/** "Behind Microsoft" (backend msrc.behind_state) */
export interface BehindMicrosoft {
  product: string;
  latest_kb: string;
  latest_build: string;
  /** "2026-12" */
  latest_month: string;
  latest_released: string | null;
  node_build: string;
  /** null: older than every month the server keeps (oldest_month) */
  node_month: string | null;
  oldest_month: string | null;
  /** null when older than every kept month */
  months_behind: number | null;
  up_to_date: boolean;
  /** The newest MSRC month the server has stored ("2026-11") */
  data_month?: string | null;
  /** The month of the newest Patch Tuesday that has passed ("2026-12") */
  current_month?: string | null;
  /** That month's data is stored (older servers: not sent - counts as loaded) */
  current_loaded?: boolean;
}

/** A list older than this may be incomplete (the list's header says so) */
export const INCOMPLETE_SEARCH_MS = 7 * 24 * 60 * 60 * 1000;

/** "Microsoft: Dec 2026 (1 month behind)" - one item of the search line, the KB and builds on hover */
/** `muOffers`: updates the last search's Microsoft Update comparison found beyond WSUS - an out-of-band update
 *  MSRC's monthly data does not list yet; while there are any, the node is not "up to date" */
export function BehindMicrosoftText({ fact, muOffers = 0 }: { fact: BehindMicrosoft; muOffers?: number }) {
  const { t } = useI18n();
  const month = formatMonth(fact.latest_month);
  // up to date with data a month old (Patch Tuesday passed, its document not stored yet): said so, not green
  const notLoaded = fact.up_to_date && fact.current_loaded === false && !!fact.current_month;
  const dataMonth = formatMonth(fact.data_month ?? fact.latest_month), current = formatMonth(fact.current_month);
  const offered = fact.up_to_date && muOffers > 0;
  const text = offered ? t(muOffers === 1 ? "patchScan.microsoft.muOffersOne" : "patchScan.microsoft.muOffers", { count: muOffers })
    : notLoaded ? t("patchScan.microsoft.notLoaded", { month: dataMonth, current })
    : fact.up_to_date ? t("patchScan.microsoft.upToDate", { month })
    : fact.months_behind === null ? t("patchScan.microsoft.behindOlder", { month, oldest: formatMonth(fact.oldest_month) })
      : fact.months_behind === 0 ? t("patchScan.microsoft.newerBuild", { month })
        : fact.months_behind === 1 ? t("patchScan.microsoft.behindOne", { month })
          : t("patchScan.microsoft.behindMany", { month, count: fact.months_behind });
  return (
    <span className={fact.up_to_date && !offered ? "text-muted-foreground" : undefined} data-testid="behind-microsoft"
      data-up-to-date={fact.up_to_date && !offered ? "true" : "false"} data-not-loaded={notLoaded ? "true" : undefined}
      title={[t("patchScan.microsoft.hint", { product: fact.product, kb: fact.latest_kb, month, build: fact.latest_build, nodeBuild: fact.node_build }),
        notLoaded && t("patchScan.microsoft.notLoadedHint", { month: dataMonth, current })].filter(Boolean).join("\n")}>
      {text}
    </span>
  );
}

/** An update list older than this may be out of date: Windows installs and replaces updates by itself
 *  (the server uses the same 6 h for "search first" in the Fleet updates installation) */
export const STALE_SEARCH_MS = 6 * 60 * 60 * 1000;

/** Hours since the last update search; null without one */
export function searchAgeHours(scan: PatchScan | null | undefined, now = Date.now()): number | null {
  const at = scan?.scanned_at ? Date.parse(scan.scanned_at) : NaN;
  return Number.isNaN(at) ? null : Math.max(0, (now - at) / 3_600_000);
}

/** Whether the last update search is older than 6 h (or there is none) */
export function isSearchStale(scan: PatchScan | null | undefined, now = Date.now()): boolean {
  const age = searchAgeHours(scan, now);
  return age === null || age * 3_600_000 > STALE_SEARCH_MS;
}

/**
 * The node's last update search (undefined while loading, null if there is none). A change of
 * `refreshKey` loads it again.
 */
export function usePatchScan(nodeId: string, refreshKey = 0): PatchScan | null | undefined {
  const [scan, setScan] = useState<PatchScan | null | undefined>(undefined);
  useEffect(() => {
    apiClient.get<{ data: PatchScan | null }>(`/patches/scan-status/${encodeURIComponent(nodeId)}`, { showErrorToast: false })
      .then((res) => setScan(res?.data ?? null))
      .catch(() => setScan(null));
  }, [nodeId, refreshKey]);
  return scan;
}

/**
 * The node's last update search, as the agent reported it: when, from where (WSUS or Windows Update;
 * on Linux the package manager, e.g. apt) and whether it worked. A failed search keeps the last update
 * list - this line says so.
 */
export function PatchScanStatus({ scan, pending, definitions = 0, muOffers = 0 }: {
  /** Updates the Microsoft Update comparison found beyond WSUS (see BehindMicrosoftText) */
  muOffers?: number;
  scan: PatchScan | null | undefined;
  /** The pending updates as the Updates tab counts them; the search's own count otherwise */
  pending?: number;
  /** Microsoft Defender signature updates, not counted in `pending` */
  definitions?: number;
}) {
  const { t } = useI18n();
  if (scan === undefined) return null;
  const age = searchAgeHours(scan);
  const stale = !!scan && isSearchStale(scan);
  // the list says what it is: on WSUS what WSUS approved; after a failed search or none for 7 days it may be incomplete
  const ran = !!scan && scan.status !== "failed" && scan.status !== "blocked";
  const incomplete = !!scan && (!ran || (age !== null && age * 3_600_000 > INCOMPLETE_SEARCH_MS));
  const ageText = age === null ? "" : age < 1 ? t("patchScan.ageMinutes", { count: Math.max(1, Math.round(age * 60)) })
    : age < 48 ? t("patchScan.ageHours", { count: Math.floor(age) }) : t("patchScan.ageDays", { count: Math.floor(age / 24) });
  const source = scan?.source === "wsus"
    ? t("patchScan.sourceWsusApproved")
    : !scan?.source || scan.source === "windows_update"
      ? t("patchScan.sourceWindowsUpdate")
      : t("patchScan.sourcePackageManager", { manager: scan.source });

  // one line of facts above the update lists (style guide: no box; state as coloured text)
  return (
    <div className="space-y-1 text-sm" data-testid="patch-scan-status">
        {!scan ? (
          <p className="text-muted-foreground">{t("patchScan.none")}</p>
        ) : (
          <>
            <p className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="text-muted-foreground">{t("patchScan.last")}</span>
              <span>{formatDateTime(scan.scanned_at)}</span>
              {/* one warning at a time: past 7 days the source item says the list may be incomplete */}
              <span className={stale && !incomplete ? "text-amber-500" : "text-muted-foreground"} data-testid="patch-scan-age">
                {t(stale && !incomplete ? "patchScan.stale" : "patchScan.age", { age: ageText })}
              </span>
              <span aria-hidden="true" className="text-muted-foreground">·</span>
              <StateText tone={scan.status === "failed" ? "bad" : scan.status === "partial" || scan.status === "blocked" ? "warn" : "good"}>
                {t(`patchScan.status.${scan.status}`)}
              </StateText>
              {scan.status !== "failed" && scan.policy?.policy_overridden && (
                <span className="text-muted-foreground" data-testid="patch-scan-policy-overridden" title={t("patchScan.policyOverriddenHint")}>
                  - {t("patchScan.policyOverridden")}
                </span>
              )}
              <span aria-hidden="true" className="text-muted-foreground">·</span>
              <span className={incomplete ? "text-amber-500" : "text-muted-foreground"} data-testid="patch-scan-source"
                title={scan.source === "wsus" ? t("patchScan.sourceWsusServer", { server: scan.server ?? "?" }) : undefined}>
                {source}{incomplete && <> - <span data-testid="patch-scan-incomplete">{t("patchScan.mayBeIncomplete")}</span></>}
              </span>
              {ran && <><span aria-hidden="true" className="text-muted-foreground">·</span><span>{t("patchScan.updates", { count: pending ?? scan.update_count ?? 0 })}</span></>}
              {ran && definitions > 0 && (
                <span className="text-muted-foreground">{t(definitions === 1 ? "patchScan.definitionsOne" : "patchScan.definitions", { count: definitions })}</span>
              )}
              {scan.microsoft && <><span aria-hidden="true" className="text-muted-foreground">·</span><BehindMicrosoftText fact={scan.microsoft} muOffers={muOffers} /></>}
            </p>
            {scan.status === "failed" && (
              <p className="text-destructive">
                {t("patchScan.failedKeep")} {scan.error && <span data-testid="patch-scan-error">{scan.error}</span>}
              </p>
            )}
            {scan.blocked_at && (
              <p className="text-amber-700 dark:text-amber-400" data-testid="patch-scan-blocked" title={scan.blocked_error ?? undefined}>
                {t(ran ? "patchScan.blockedKeep" : "patchScan.blockedNone", { at: formatDateTime(scan.blocked_at) })}
              </p>
            )}
          </>
        )}
    </div>
  );
}
