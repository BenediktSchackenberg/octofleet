"use client";

import Link from "next/link";
import { useI18n } from "@/lib/i18n-context";
import { formatDate, formatDateTime, formatDateTimeMinutes, formatNumber } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { LoadedList, type Loaded } from "@/components/discovery/loaded";
import { countKey } from "@/lib/plural";

export type MethodStatus = { method: string; name?: string; sourceId?: string; enabled?: boolean; dc?: string;
  lastRunAt: string | null; lastOkAt: string | null; counts: Record<string, unknown>;
  lastError: string | null; lastErrorAt: string | null; ok: boolean; failures?: number; durationSeconds?: number | null;
  /** counted methods (neighbor, pxe): what is true now - distinct devices, reporting agents, the last hours' counts */
  live?: { devices: number; agents?: number; windowHours: number; windowSince?: string | null; window: Record<string, number> };
  /** since when `counts` (the lifetime totals of a counted method) run */
  countsSince?: string | null };

/** How long a run took, in words: seconds below two minutes, else minutes, else hours */
export function duration(t: Translate, seconds: number): string {
  if (seconds < 120) return t("discovered.status.seconds", { n: formatNumber(Math.round(seconds)) });
  if (seconds < 7200) return t("discovered.status.minutes", { n: formatNumber(Math.round(seconds / 60)) });
  return t("discovered.status.hours", { n: formatNumber(seconds / 3600, { maximumFractionDigits: 1 }) });
}

type Translate = (key: string, vars?: Record<string, string | number>) => string;
const n = (value: unknown) => formatNumber(Number(value ?? 0));

/** A DNS failure reason in words */
export const ptrReason = (t: Translate, reason: string) =>
  ["timeout", "servfail", "no_resolver", "error"].includes(reason) ? t(`discovered.ptrReason.${reason}`) : reason;

/** The method's name: AD sources by their name (a text; the link is the source's UUID) */
export function methodName(t: Translate, status: MethodStatus) {
  if (status.method.startsWith("ad:")) return t("discovered.status.ad", { name: status.name ?? status.method.slice(3) });
  if (status.method.startsWith("addc:")) return t("discovered.status.addc", { dc: status.dc ?? "-", name: status.name ?? "-" });
  const known = ["neighbor", "probe", "pxe", "ptr", "ssh_banner", "os_eol_sync", "oui_sync", "fingerprint", "snmp", "discovery_key",
    "ad_dns", "neighbor_ptr"];
  return known.includes(status.method) ? t(`discovered.status.${status.method}`) : status.method;
}

/** Neighbor entries that are not devices, per reason: " - 3 filtered: 1 broadcast, 2 container or virtual bridge" */
function filteredText(t: Translate, counts: Record<string, unknown>, prefix: string, key: string): string {
  const parts = Object.entries(counts).filter(([name, value]) => name.startsWith(prefix) && Number(value) > 0)
    .map(([name, value]) => [name.slice(prefix.length), Number(value)] as const);
  if (!parts.length) return "";
  const total = parts.reduce((sum, [, value]) => sum + value, 0);
  return " - " + t(key, { n: n(total), reasons: parts.map(([name, value]) => `${n(value)} ${t(`discovered.filterReason.${name}`)}`).join(", ") });
}

/** The last run in numbers, in words */
export function methodResult(t: Translate, status: MethodStatus): string {
  const c = status.counts ?? {};
  const live = liveSummary(t, status);
  if (live) return live.short;
  const kind = status.method.startsWith("ad:") ? "ad" : status.method.startsWith("addc:") ? "addc" : status.method;
  switch (kind) {
    case "ad": {
      if (c.computers === undefined) return "";
      const skipped = Array.isArray(c.skipped) ? c.skipped as string[] : [];
      return t(c.full ? "discovered.result.adFull" : "discovered.result.adDelta", { computers: n(c.computers), dc: String(c.dc ?? "-") })
        + (c.new !== undefined ? " - " + t("discovered.result.adChanges", { new: n(c.new), removed: n(c.removed) }) : "")
        + (skipped.length ? " - " + t("discovered.result.adSkipped", { dcs: skipped.join(", ") }) : "");
    }
    case "addc":
      return status.ok ? t("discovered.result.addcAnswered") : "";
    case "neighbor":
      return t("discovered.result.neighbor", { reports: n(c.reports), saved: n(c.saved), skipped: n(c.skipped) })
        + filteredText(t, c, "filtered_", "discovered.result.filtered") + filteredText(t, c, "cleaned_", "discovered.result.cleaned");
    case "probe":
      return t("discovered.result.probe", { cidr: String(c.cidr ?? "-"), hits: n(c.hits), addresses: n(c.addresses) });
    case "pxe":
      return t("discovered.result.pxe", { registrations: n(c.registrations), new: n(c.new) });
    case "ad_dns": {
      const reasons = Object.entries((c.reasons ?? {}) as Record<string, number>)
        .map(([reason, count]) => `${n(count)} ${ptrReason(t, reason)}`).join(", ");
      return (c.total === undefined ? "" : t(countKey("discovered.result.adDns", Number(c.total)), { ok: n(c.ok), total: n(c.total), nxdomain: n(c.nxdomain), failed: n(c.failed) })
        + (reasons ? ` (${reasons})` : ""))
        + (Number(c.conflicts ?? 0) > 0 ? (c.total === undefined ? "" : " - ") + t("discovered.result.adDnsConflicts", { n: n(c.conflicts) }) : "");
    }
    case "neighbor_ptr":
    case "ptr": {
      const reasons = Object.entries((c.reasons ?? {}) as Record<string, number>)
        .map(([reason, count]) => `${n(count)} ${ptrReason(t, reason)}`).join(", ");
      return t("discovered.result.ptr", { named: n(c.named), total: n(c.total), nxdomain: n(c.nxdomain), failed: n(c.failed) })
        + (reasons ? ` (${reasons})` : "");
    }
    case "fingerprint":
      return t("discovered.result.fingerprint", { hosts: n(c.hosts), ports: Object.entries((c.ports ?? {}) as Record<string, number>)
        .map(([port, count]) => `${port} ${n(count)}`).join(", ") || "-" });
    case "snmp":
      return t("discovered.result.snmp", { ok: n(c.ok), total: n(c.total) });
    case "discovery_key":
      return c.secrets === undefined ? "" : t("discovered.result.discoveryKey", { secrets: n(c.secrets), current: n(c.current),
        reencrypted: n(c.reencrypted), undecryptable: n(c.undecryptable) });
    case "os_eol_sync":
      return c.releases === undefined ? "" : t("discovered.result.eol", { products: n(c.products), releases: n(c.releases) });
    case "ssh_banner":
      return t("discovered.result.ssh", { banner: n(c.banner), total: n(c.total), timeout: n(c.timeout), reset: n(c.reset) });
    default:
      return Object.entries(c).map(([key, value]) => `${key}: ${String(value)}`).join(", ");
  }
}

/** A counted method's line from what is true now (R6-13): "112 devices seen by 24 agents"; the last day's reports
 *  and filtered entries, and the lifetime totals ("entries processed since ...") only in the details. The lifetime
 *  totals add every report's whole neighbor table again, so they are no device count. */
function liveSummary(t: Translate, status: MethodStatus): { short: string; details: string[] } | null {
  const live = status.live;
  if (!live || !["neighbor", "pxe"].includes(status.method)) return null;
  const c = status.counts ?? {};
  const w = live.window ?? {};
  const devices = t(countKey("discovered.live.devices", live.devices), { n: n(live.devices) });
  const since = status.countsSince ? formatDate(status.countsSince) : "-";
  // the window's counts started less than windowHours ago (right after the upgrade that added them): "Since <time>"
  // until a whole day is counted, never "Last 24 h" for a shorter time (R7-2)
  const windowKey = (key: string, count: number) =>
    countKey(live.windowSince ? `${key}Since` : key, count);
  const windowValues = { hours: live.windowHours, since: live.windowSince ? formatDateTimeMinutes(live.windowSince) : "" };
  if (status.method === "pxe") {
    const registrations = Number(w.registrations ?? 0);
    return { short: t("discovered.live.pxe", { devices }),
      details: [t(windowKey("discovered.live.pxeWindow", registrations), { ...windowValues, n: n(registrations), new: n(w.new) }),
        t("discovered.live.pxeSince", { date: since, registrations: n(c.registrations), new: n(c.new) })] };
  }
  const agents = Number(live.agents ?? 0);
  const reports = Number(w.reports ?? 0);
  const filtered = Object.entries(w).filter(([key]) => key.startsWith("filtered_")).reduce((all, [, v]) => all + Number(v ?? 0), 0);
  return { short: t("discovered.live.neighbor", { devices, agents: t(countKey("discovered.live.agents", agents), { n: n(agents) }) }),
    details: [t(windowKey("discovered.live.window", reports), { ...windowValues, n: n(reports) })
      + (filtered ? filteredText(t, w, "filtered_", "discovered.result.filtered") : ""),
      t("discovered.live.since", { date: since, saved: n(c.saved), reports: n(c.reports) })
        + filteredText(t, c, "filtered_", "discovered.result.filtered") + filteredText(t, c, "cleaned_", "discovered.result.cleaned")] };
}

/**
 * A method's last run as one short line and the breakdown behind it (shown on expand). A counted method (neighbor
 * reports, PXE) says what is true now: "112 devices seen by 24 agents", the last day and the lifetime totals below.
 */
export function methodSummary(t: Translate, status: MethodStatus): { short: string; details: string[] } {
  const c = status.counts ?? {};
  const live = liveSummary(t, status);
  if (live) return live;
  const sum = (prefix: string) => Object.entries(c).filter(([key]) => key.startsWith(prefix)).reduce((all, [, v]) => all + Number(v ?? 0), 0);
  if (status.method === "neighbor" && c.reports !== undefined) {
    const filtered = sum("filtered_");
    return { short: t("discovered.resultShort.neighbor", { saved: n(c.saved), reports: n(c.reports) })
        + (filtered ? " - " + t("discovered.resultShort.filtered", { n: n(filtered) }) : ""),
      details: [t("discovered.result.neighbor", { reports: n(c.reports), saved: n(c.saved), skipped: n(c.skipped) }),
        filteredText(t, c, "filtered_", "discovered.result.filtered").slice(3), filteredText(t, c, "cleaned_", "discovered.result.cleaned").slice(3)]
        .filter(Boolean) };
  }
  if (status.method.startsWith("ad:") && c.computers !== undefined) {
    const skipped = Array.isArray(c.skipped) ? c.skipped as string[] : [];
    return { short: t(c.full ? "discovered.result.adFull" : "discovered.result.adDelta", { computers: n(c.computers), dc: String(c.dc ?? "-") })
        + (c.new !== undefined ? " - " + t("discovered.result.adChanges", { new: n(c.new), removed: n(c.removed) }) : ""),
      details: skipped.length ? [t("discovered.result.adSkipped", { dcs: skipped.join(", ") })] : [] };
  }
  if (["ptr", "neighbor_ptr"].includes(status.method) && c.total !== undefined)
    return { short: t("discovered.resultShort.ptr", { named: n(c.named), total: n(c.total) }),
      details: [methodResult(t, status)] };
  if (status.method === "ad_dns" && c.total !== undefined)
    return { short: t(countKey("discovered.resultShort.adDns", Number(c.total)), { ok: n(c.ok), total: n(c.total) }), details: [methodResult(t, status)] };
  if (status.method === "ssh_banner" && c.total !== undefined)
    return { short: t("discovered.resultShort.ssh", { banner: n(c.banner), total: n(c.total) }), details: [methodResult(t, status)] };
  return { short: methodResult(t, status), details: [] };
}

/** The AD page at the source(s) whose DCs were skipped: one source is opened and marked there, more -> the page */
export const adSourcesHref = (sourceIds: string[]) => {
  const ids = [...new Set(sourceIds)];
  return ids.length === 1 ? `/settings/discovery/ad?source=${encodeURIComponent(ids[0])}` : "/settings/discovery/ad";
};

/** Where a method is configured (its error is in full there) */
export function methodPage(method: string): string {
  if (method.startsWith("ad:") || method.startsWith("addc:") || method === "ad_dns") return "/settings/discovery/ad";
  if (["neighbor", "neighbor_ptr"].includes(method)) return "/settings/discovery/neighbors";
  if (["probe", "ptr", "ssh_banner", "fingerprint", "snmp"].includes(method)) return "/settings/discovery/probe";
  if (["oui_sync", "os_eol_sync"].includes(method)) return "/settings/discovery/reference";
  return "/settings/discovery";
}

/** A short result with its breakdown on expand */
export function ResultText({ summary, testId }: { summary: { short: string; details: string[] }; testId?: string }) {
  const { t } = useI18n();
  if (!summary.details.length) return <span data-testid={testId}>{summary.short || "-"}</span>;
  return (
    <details className="group" data-testid={testId}>
      <summary className="cursor-pointer list-none [&::-webkit-details-marker]:hidden">
        {summary.short} <span className="text-xs text-muted-foreground underline decoration-dotted group-open:hidden">{t("discovery.more")}</span></summary>
      <ul className="mt-1 space-y-0.5 text-xs text-muted-foreground">{summary.details.map((line) => <li key={line}>{line}</li>)}</ul>
    </details>
  );
}

/** Settings -> Discovery: every method's last run, its counts and its last error with the reason */
export function MethodStatusBlock({ list }: { list: Loaded<MethodStatus[]> }) {
  const { t } = useI18n();
  return (
    <LoadedList list={list} empty={t("discovered.status.none")} testId="discovery-status">{(items) => (
      <Table data-testid="discovery-status">
        <TableHeader><TableRow>
          <TableHead>{t("discovered.status.method")}</TableHead><TableHead>{t("discovered.status.lastRun")}</TableHead>
          <TableHead>{t("discovered.status.result")}</TableHead><TableHead>{t("discovered.status.lastError")}</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          {items.map((status) => (
            <TableRow key={status.method} data-testid={`discovery-status-${status.method}`}>
              <TableCell className="font-medium">{methodName(t, status)}</TableCell>
              <TableCell>{status.lastRunAt ? formatDateTime(status.lastRunAt) : "-"}
                {status.durationSeconds != null && <div className="text-xs text-muted-foreground" data-testid={`discovery-status-duration-${status.method}`}>
                  {t("discovered.status.took", { duration: duration(t, status.durationSeconds) })}</div>}
                {!status.ok && <div className="text-xs"><StateText tone="bad">
                  {(status.failures ?? 0) > 1 ? t("discovered.status.failedInRow", { n: status.failures ?? 0 }) : t("discovered.status.failed")}
                </StateText></div>}</TableCell>
              <TableCell className="max-w-96 whitespace-normal text-sm"><ResultText summary={methodSummary(t, status)} /></TableCell>
              {/* the error in at most two lines, its full text on hover and on the method's own page */}
              <TableCell className="max-w-80 whitespace-normal text-xs">
                {status.lastError
                  ? <><div className="line-clamp-2" title={status.lastError}><StateText tone={status.ok ? undefined : "bad"}>{status.lastError}</StateText></div>
                    <div className="text-muted-foreground">{status.lastErrorAt && formatDateTime(status.lastErrorAt)}
                      {methodPage(status.method) !== "/settings/discovery" && <>{" - "}
                        <Link className="underline hover:text-foreground" href={methodPage(status.method)}>{t("discovery.details")}</Link></>}</div></>
                  : <span className="text-muted-foreground">-</span>}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    )}</LoadedList>
  );
}

/** A skipped DC's reason in two or three words, from the server's text (the full text is in Settings -> Discovery) */
export function dcReasonShort(t: Translate, text: string | null): string {
  const value = text ?? ""; // i18n-ignore: matches the backend's messages (discovery_trust.diagnose_tls)
  const key = value.includes("closed the TLS handshake") ? "noCertificate"
    : value.includes("certificate expired") ? "expired"
    : value.includes("does not match the certificate") ? "nameMismatch"
    : value.includes("certificate not trusted") ? "untrusted"
    : value.includes("cannot be resolved") ? "dns"
    : value.includes("not reachable") || value.includes("timed out") ? "unreachable"
    : "other";
  return t(`discovered.status.dcReason.${key}`);
}

/**
 * Fleet -> Discovered: one short line per method whose last run failed (red), pointing to Settings -> Discovery.
 * A domain controller that was skipped while another one answered is a warning, not a failure: one amber line per
 * reason ("1 domain controller skipped - no LDAPS certificate"), a link to the source on the AD page where the long
 * explanation and the fix are. When no DC
 * answered, the AD source's own line is red and its DCs add nothing.
 */
export function MethodFailures({ list }: { list: MethodStatus[] }) {
  const { t } = useI18n();
  const failed = list.filter((status) => !status.ok && status.lastError && !status.method.startsWith("addc:"));
  const failedSources = new Set(failed.filter((status) => status.method.startsWith("ad:")).map((status) => status.method.slice(3)));
  const skipped = new Map<string, string[]>();  // reason -> the source of each skipped DC
  for (const status of list) {
    if (!status.method.startsWith("addc:") || status.ok || !status.lastError) continue;
    if (failedSources.has(status.method.split(":")[1])) continue;
    const reason = dcReasonShort(t, status.lastError);
    skipped.set(reason, [...(skipped.get(reason) ?? []), status.method.split(":")[1]]);
  }
  if (failed.length === 0 && skipped.size === 0) return null;
  return (
    <div className="space-y-1 text-sm" data-testid="discovered-method-failures">
      {failed.length > 0 && <div role="alert" className="space-y-1">
        {/* one short line each: the full error is on the method's settings page (and on hover) */}
        {failed.map((status) => (
          <p key={status.method} className="truncate" title={status.lastError ?? undefined}>
            <StateText tone="bad">{t("discovered.status.failedShort", { method: methodName(t, status) })}</StateText>{" "}
            <Link href={methodPage(status.method)} className="underline hover:text-foreground">{t("discovered.status.seeSettings")}</Link>
          </p>
        ))}</div>}
      {/* the count links to the source on the AD page (one source: opened and marked there), where reason and fix are */}
      {[...skipped].map(([reason, sources]) => (
        <p key={reason} data-testid="discovered-dc-skipped">
          <Link href={adSourcesHref(sources)} className="underline decoration-amber-500/60 underline-offset-2 hover:decoration-amber-500">
            <StateText tone="warn">{t(countKey("discovered.status.dcSkippedLine", sources.length), { n: sources.length, reason })}</StateText>
            {" "}{t("discovered.status.seeSettings")}</Link>
        </p>
      ))}
    </div>
  );
}
