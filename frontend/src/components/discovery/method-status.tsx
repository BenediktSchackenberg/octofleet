"use client";

import Link from "next/link";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime, formatNumber } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { LoadedList, type Loaded } from "@/components/discovery/loaded";

export type MethodStatus = { method: string; name?: string; sourceId?: string; enabled?: boolean; dc?: string;
  lastRunAt: string | null; lastOkAt: string | null; counts: Record<string, unknown>;
  lastError: string | null; lastErrorAt: string | null; ok: boolean; failures?: number; durationSeconds?: number | null };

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
      return (c.total === undefined ? "" : t("discovered.result.adDns", { ok: n(c.ok), total: n(c.total), nxdomain: n(c.nxdomain), failed: n(c.failed) })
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
              <TableCell className="max-w-96 whitespace-normal text-sm">{methodResult(t, status) || "-"}</TableCell>
              <TableCell className="max-w-96 whitespace-normal text-xs">
                {status.lastError
                  ? <><StateText tone={status.ok ? undefined : "bad"}>{status.lastError}</StateText>
                    {status.lastErrorAt && <div className="text-muted-foreground">{formatDateTime(status.lastErrorAt)}</div>}</>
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
 * reason ("1 domain controller skipped - no LDAPS certificate"); the long explanation stays in Settings. When no DC
 * answered, the AD source's own line is red and its DCs add nothing.
 */
export function MethodFailures({ list }: { list: MethodStatus[] }) {
  const { t } = useI18n();
  const failed = list.filter((status) => !status.ok && status.lastError && !status.method.startsWith("addc:"));
  const failedSources = new Set(failed.filter((status) => status.method.startsWith("ad:")).map((status) => status.method.slice(3)));
  const skipped = new Map<string, number>();
  for (const status of list) {
    if (!status.method.startsWith("addc:") || status.ok || !status.lastError) continue;
    if (failedSources.has(status.method.split(":")[1])) continue;
    const reason = dcReasonShort(t, status.lastError);
    skipped.set(reason, (skipped.get(reason) ?? 0) + 1);
  }
  if (failed.length === 0 && skipped.size === 0) return null;
  const settings = <Link href="/settings/discovery" className="underline hover:text-foreground">{t("discovered.status.seeSettings")}</Link>;
  return (
    <div className="space-y-1 text-sm" data-testid="discovered-method-failures">
      {failed.length > 0 && <div role="alert" className="space-y-1">
        {failed.map((status) => (
          <p key={status.method}>
            <StateText tone="bad">{t("discovered.status.failedLine", { method: methodName(t, status), error: status.lastError ?? "" })}</StateText>{" "}
            {settings}
          </p>
        ))}</div>}
      {[...skipped].map(([reason, count]) => (
        <p key={reason} data-testid="discovered-dc-skipped">
          <StateText tone="warn">{t("discovered.status.dcSkippedLine", { n: count, reason })}</StateText>{" "}{settings}
        </p>
      ))}
    </div>
  );
}
