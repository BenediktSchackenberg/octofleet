"use client";
/* eslint-disable react/jsx-key -- fact rows are [label, value] tuples, not lists: Facts renders each value once in its own row */

import { useEffect, useState } from "react";
import { ChevronRight } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { formatDateTime, formatNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { FactGroup, FactGroups, StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { STATUS_LABEL, statusFromLastSeen } from "@/lib/node-status";

interface Capabilities {
  node_id: string;
  sensors: Record<string, boolean> | string;
  agent_version: string;
  os_type: string;
  os_version: string;
  kernel_build: string;
  permissions: Record<string, unknown> | string;
  last_seen: string;
}

interface HealthEntry {
  ts: string;
  metadata: {
    sensor?: string;
    queue_depth?: number;
    drop_count?: number;
    watcher_count?: number;
    cpu_overhead_estimate?: string;
    tracked_connections?: number;
  };
}

/** The sensors the Windows agent knows (their names and what they watch are translated: sensors.sensor.<key>) */
const KNOWN_SENSORS = ["file_audit", "process_monitor", "network_monitor", "registry_monitor", "logon_events", "service_changes"];

function parseSensors(raw: Record<string, boolean> | string | null): Record<string, boolean> {
  if (!raw) return {};
  if (typeof raw === "string") {
    try { return JSON.parse(raw); } catch { return {}; }
  }
  return raw;
}

function parsePermissions(raw: Record<string, unknown> | string | null): Record<string, unknown> {
  if (!raw) return {};
  if (typeof raw === "string") {
    try { return JSON.parse(raw); } catch { return {}; }
  }
  return raw;
}

/** The agent's event sensors on one node: is the monitoring working? The agent (version, runs as, last
 *  report), its health (queue, dropped events, watchers, CPU overhead), which sensors are on, and the
 *  health history. Display only - the sensors are configured in the monitoring profiles. */
export function MonitoringHealthPanel({ nodeId, linux = false }: { nodeId: string; linux?: boolean }) {
  const { t } = useI18n();
  const [caps, setCaps] = useState<Capabilities | null>(null);
  const [health, setHealth] = useState<HealthEntry[]>([]);
  const [loading, setLoading] = useState(true);
  // when the data arrived: "online" is judged against it, not against a clock read during render
  const [loadedAt, setLoadedAt] = useState(0);

  useEffect(() => {
    if (!nodeId) return;
    Promise.all([
      apiClient.get<Capabilities>(`/agents/${nodeId}/capabilities`, { showErrorToast: false }).catch(() => null),
      apiClient.get<{ history: HealthEntry[] }>(`/agents/${nodeId}/health/history?limit=20`, { showErrorToast: false })
        .then((r) => r || { history: [] }).catch(() => ({ history: [] as HealthEntry[] })),
    ]).then(([capsData, healthData]) => {
      setCaps(capsData);
      setLoadedAt(Date.now());
      setHealth(healthData?.history || []);
      setLoading(false);
    });
  }, [nodeId]);

  if (loading) return <p className="text-sm text-muted-foreground">{t("common.loading")}</p>;
  // Empty is one line (style guide rule 7); on a Linux node without sensors also without the Windows
  // sensors' introduction
  if (!caps) {
    return (
      <div className="space-y-4" data-testid="sensors-none">
        {!linux && <p className="max-w-3xl text-sm text-muted-foreground">{t("sensors.intro")}</p>}
        <p className="text-sm text-muted-foreground">{t(linux ? "sensors.noneLinux" : "sensors.none")}</p>
      </div>
    );
  }

  const sensors = parseSensors(caps.sensors ?? null);
  const permissions = parsePermissions(caps.permissions ?? null);
  // the node status rule of the server (online 5 minutes, away an hour), not one of its own
  const status = statusFromLastSeen(caps.last_seen, loadedAt);
  const last = health[0]?.metadata;
  const queue = last?.queue_depth ?? 0;
  const drops = last?.drop_count ?? 0;
  const entries = Object.entries(sensors);
  const active = entries.filter(([, on]) => on).length;
  const name = (key: string) => (KNOWN_SENSORS.includes(key) ? t(`sensors.sensor.${key}.name`) : key.replace(/_/g, " "));
  const what = (key: string) => (KNOWN_SENSORS.includes(key) ? t(`sensors.sensor.${key}.what`) : "");

  return (
    <div className="space-y-7">
      <p className="max-w-3xl text-sm text-muted-foreground">{t("sensors.intro")}</p>
      <FactGroups>
        <FactGroup title={t("sensors.agent")} items={[
          [t("common.status"), <span data-testid="sensors-agent-status"><StateText tone={status === "online" ? "good" : status === "away" ? "warn" : "bad"}>{t(STATUS_LABEL[status])}</StateText></span>],
          [t("nodeDetail.version"), caps.agent_version ? <span className="font-mono text-xs">{caps.agent_version}</span> : null],
          [t("nodes.os"), [caps.os_type, caps.kernel_build ? `Build ${caps.kernel_build}` : null].filter(Boolean).join(" ") || null], // i18n-ignore
          [t("sensors.runsAs"), permissions.is_admin ? <StateText tone="warn">{t("sensors.admin")}</StateText>
            : permissions.service_account ? String(permissions.service_account) : null],
          [t("sensors.lastReport"), caps.last_seen ? formatDateTime(caps.last_seen) : null],
        ]} />
        {last && (
          <FactGroup title={t("sensors.health")} items={[
            [t("sensors.queue"), <StateText tone={queue > 1000 ? "bad" : queue > 100 ? "warn" : undefined}>{formatNumber(queue)}</StateText>],
            [t("sensors.dropped"), <StateText tone={drops > 0 ? "bad" : "good"}>{formatNumber(drops)}</StateText>],
            [t("sensors.watchers"), last.watcher_count != null ? String(last.watcher_count) : null],
            [t("sensors.cpu"), last.cpu_overhead_estimate ?? null],
          ]} />
        )}
      </FactGroups>
      {drops > 0 && <p className="text-sm text-red-500">{t("sensors.dropsHint")}</p>}

      <FactGroup title={t("sensors.sensorsActive", { active, total: entries.length })} items={entries.map(([key, on]): [string, React.ReactNode] => [
        name(key),
        <span>
          <StateText tone={on ? "good" : undefined}>{on ? t("sensors.on") : t("sensors.off")}</StateText>
          {what(key) && <span className="text-muted-foreground"> · {what(key)}</span>}
        </span>,
      ])} />

      {health.length > 1 && (
        <details className="group">
          <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-semibold [&::-webkit-details-marker]:hidden">
            <ChevronRight className="h-4 w-4 text-muted-foreground transition-transform group-open:rotate-90" aria-hidden="true" />
            {t("sensors.history", { count: Math.min(health.length, 20) })}
          </summary>
          <div className="mt-2 border-t">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("sensors.time")}</TableHead>
                  <TableHead className="text-right">{t("sensors.queue")}</TableHead>
                  <TableHead className="text-right">{t("sensors.dropped")}</TableHead>
                  <TableHead className="text-right">{t("sensors.watchers")}</TableHead>
                  <TableHead className="text-right">{t("sensors.cpu")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {health.slice(0, 20).map((h, i) => (
                  <TableRow key={i}>
                    <TableCell className="text-xs">{formatDateTime(h.ts)}</TableCell>
                    <TableCell className="text-right font-mono text-xs">{h.metadata?.queue_depth ?? 0}</TableCell>
                    <TableCell className={`text-right font-mono text-xs ${(h.metadata?.drop_count ?? 0) > 0 ? "text-red-500" : ""}`}>{h.metadata?.drop_count ?? 0}</TableCell>
                    <TableCell className="text-right font-mono text-xs">{h.metadata?.watcher_count ?? "-"}</TableCell>
                    <TableCell className="text-right text-xs">{h.metadata?.cpu_overhead_estimate ?? "-"}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </details>
      )}
    </div>
  );
}
