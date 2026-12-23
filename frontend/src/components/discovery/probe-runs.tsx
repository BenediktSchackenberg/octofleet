"use client";

import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { BusyButton, RunningSince } from "@/components/ui/busy-button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ResultText, ptrReason } from "./method-status";
import { LoadedList, type Loaded } from "./loaded";

export type Probe = { id: string; cidr: string; status: string; found: number; created_at?: string; error?: string | null;
  /** when the current run started (server time) */
  started_at?: string | null;
  progress?: { done: number; of: number } | null;
  stats?: { addresses: number; hits: number;
    ptr: { total: number; named: number; nxdomain: number; failed: number; reasons: Record<string, number>; resolverDown?: string };
    ssh: { total: number; banner: number; timeout: number; reset: number };
    fingerprint?: { hosts: number; ports?: Record<string, number> } } | null };

const PROBE_STATES = ["queued", "running", "paused", "completed", "failed", "timed_out", "cancelled"];

/** A probe waits for its turn or runs (a paused one waits for its window: no polling for that) */
export const probeActive = (p: Pick<Probe, "status">) => p.status === "queued" || p.status === "running";

/** Settings -> Discovery -> Subnet probe: the probe runs with their state, progress, Cancel/Resume and results */
export function ProbeRuns({ probes, canEdit, onChanged }: { probes: Loaded<Probe[]>; canEdit: boolean; onChanged: () => Promise<void> }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  const probeAction = async (id: string, action: "cancel" | "resume") => {
    if (await apiClient.post(`/discovery/probes/${id}/${action}`, {})) await onChanged();
  };
  return (
    <LoadedList list={probes} empty={d("noProbes")} testId="discovery-probes">{(items) => (
      <Table>
        <TableHeader><TableRow>
          <TableHead>{d("subnet")}</TableHead><TableHead>{d("state")}</TableHead>
          <TableHead>{d("found")}</TableHead><TableHead>{d("queuedAt")}</TableHead>
          <TableHead>{t("discovered.status.result")}</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          {items.map((probe) => (
            <TableRow key={probe.id}>
              <TableCell className="font-mono text-xs">{probe.cidr}</TableCell>
              <TableCell data-testid={`discovery-probe-state-${probe.id}`}>
                <div>{probeActive(probe)
                  ? <RunningSince since={probe.status === "running" ? probe.started_at : null} text={d(`probe.state.${probe.status}`)}
                    testId={`discovery-probe-running-${probe.id}`} />
                  : PROBE_STATES.includes(probe.status) ? d(`probe.state.${probe.status}`) : probe.status}</div>
                {probe.progress && probe.status !== "completed" && <div className="text-xs text-muted-foreground">
                  {d("probe.progress", { done: probe.progress.done, of: probe.progress.of })}</div>}
                {canEdit && ["queued", "running", "paused"].includes(probe.status) &&
                  <BusyButton size="sm" variant="outline" onAction={() => probeAction(probe.id, "cancel")}>{d("probe.cancel")}</BusyButton>}
                {canEdit && ["timed_out", "failed", "cancelled"].includes(probe.status) && (probe.progress?.done ?? 0) < (probe.progress?.of ?? 0) &&
                  <BusyButton size="sm" variant="outline" onAction={() => probeAction(probe.id, "resume")}>{d("probe.resume")}</BusyButton>}
              </TableCell>
              <TableCell>{probe.found}</TableCell>
              <TableCell>{probe.created_at ? formatDateTime(probe.created_at) : "-"}</TableCell>
              {/* the error, then one short line; reverse DNS, SSH and fingerprinting on expand */}
              <TableCell className="max-w-md whitespace-normal text-xs" data-testid={`discovery-probe-result-${probe.id}`}>
                {probe.error && <div className="line-clamp-2" title={probe.error}><StateText tone="bad">{probe.error}</StateText></div>}
                {probe.stats?.ptr?.resolverDown && <div>
                  <StateText tone="bad">{t("discovered.result.ptrDown", { reason: ptrReason(t, probe.stats.ptr.resolverDown) })}</StateText></div>}
                {probe.stats && <ResultText summary={{ short: t("discovered.result.probe", { cidr: probe.cidr, hits: probe.stats.hits,
                  addresses: probe.stats.addresses }), details: [
                  probe.stats.ptr && probe.stats.ptr.total > 0 && !probe.stats.ptr.resolverDown ? t("discovered.result.ptr", { named: probe.stats.ptr.named,
                    total: probe.stats.ptr.total, nxdomain: probe.stats.ptr.nxdomain, failed: probe.stats.ptr.failed })
                    + (probe.stats.ptr.failed ? ` (${Object.entries(probe.stats.ptr.reasons).map(([r, c]) => `${c} ${ptrReason(t, r)}`).join(", ")})` : "") : "",
                  probe.stats.ssh && probe.stats.ssh.total > 0 ? t("discovered.result.ssh", { banner: probe.stats.ssh.banner,
                    total: probe.stats.ssh.total, timeout: probe.stats.ssh.timeout, reset: probe.stats.ssh.reset }) : "",
                  probe.stats.fingerprint ? t("discovered.result.fingerprint", { hosts: probe.stats.fingerprint.hosts,
                    ports: Object.entries(probe.stats.fingerprint.ports ?? {}).map(([port, count]) => `${port} ${count}`).join(", ") || "-" }) : "",
                ].filter(Boolean) }} testId={`discovery-probe-summary-${probe.id}`} />}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    )}</LoadedList>
  );
}
