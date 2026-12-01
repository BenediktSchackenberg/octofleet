"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { apiClient } from "@/lib/api-client";
import { hwText } from "@/lib/hardware";
import { useI18n } from "@/lib/i18n-context";
import { AlertTriangle, CircleAlert, CircleX, HardDrive, Info, Server } from "lucide-react";
import { PageHeader } from "@/components/ui/PageHeader";
import { FactGroup, FactGroups, Section, StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

/** Issues shown at once; the rest open below */
const ISSUES_SHOWN = 10;

interface FleetHardware {
  nodeCount: number;
  cpuTypes: { name: string; count: number }[];
  ramDistribution: Record<string, number>;
  storage: {
    totalTB: number;
    freeTB: number;
    usedTB: number;
    usedPercent: number;
  };
  diskHealth: { healthy: number; warning: number; critical: number };
  physicalDiskHealth: { healthy: number; warning: number; unhealthy: number; virtual?: number; unknown: number };
  diskTypes: { ssd: number; hdd: number; virtual?: number; unknown: number };
  busTypes: { name: string; count: number }[];
  physicalDisks: Array<{
    nodeId: string;
    hostname: string;
    deviceId?: string | null;
    model: string;
    sizeGB: number;
    busType: string | null;
    interfaceType?: string | null;
    isSsd: boolean | null;
    isVirtual?: boolean;
    healthStatus: string | null;
    health?: Health;
    temperature: number | null;
    wearLevel: number | null;
  }>;
  issues: {
    nodeId: string; hostname: string; issue: string; severity: string;
    kind?: string; drive?: string; usedPercent?: number; model?: string; status?: string;
    partition?: string; freeMB?: number; diskNumber?: number; count?: number; error?: string;
  }[];
}

type FleetIssue = FleetHardware["issues"][number];
type T = (key: string, vars?: Record<string, string | number>) => string;

/** An issue in the reader's language; the API's English text when the kind is unknown */
export function issueText(t: T, issue: FleetIssue): string {
  switch (issue.kind) {
    case "volumeUsage": return t("hardwareFleet.issueVolumeUsage", { drive: issue.drive ?? "?", percent: issue.usedPercent ?? 0 });
    case "diskHealth": return t("hardwareFleet.issueDiskHealth", { model: issue.model ?? "?", status: issue.status ?? "?" });
    case "recoveryLow": return t("hardwareFleet.issueRecoveryLow", { free: issue.freeMB ?? 0 });
    case "systemPartitionFull":
      return t("hardwareFleet.issueSystemPartitionFull", { partition: t(`nodeDetail.partition.${issue.partition ?? "efi"}`), percent: issue.usedPercent ?? 0 });
    case "winreDisabled": return t("hardwareFleet.issueWinreDisabled");
    case "efiMissing": return t("hardwareFleet.issueEfiMissing");
    case "msrMissing": return t("hardwareFleet.issueMsrMissing", { disk: issue.diskNumber ?? 0 });
    case "msrMultiple": return t("hardwareFleet.issueMsrMultiple", { disk: issue.diskNumber ?? 0, count: issue.count ?? 2 });
    case "secureBootCerts2011": return t("hardwareFleet.issueSecureBootCerts2011");
    case "secureBootUpdatePending": return t("hardwareFleet.issueSecureBootUpdatePending", { status: issue.status ?? "?" });
    case "secureBootUpdateError": return t("hardwareFleet.issueSecureBootUpdateError", { error: issue.error ?? "?" });
    case "bootManager2011": return t("hardwareFleet.issueBootManager2011");
    default: return issue.issue;
  }
}

// "virtual": a disk of a virtual machine without a health status – no SMART, its health belongs to
// the host's storage; neutral, not a problem (unlike "unknown" on a physical disk).
type Health = "healthy" | "warning" | "unhealthy" | "virtual" | "unknown";

function healthOf(status: string | null, isVirtual?: boolean): Health {
  const s = (status || "").toLowerCase();
  if (s === "healthy") return "healthy";
  if (s === "warning" || s === "degraded") return "warning";
  if (s === "unhealthy" || s === "failed") return "unhealthy";
  return isVirtual ? "virtual" : "unknown";
}

// Short device name: "\\.\PHYSICALDRIVE1" → "Disk 1" (as in Disk Management), "/dev/sda" → "sda".
function deviceLabel(deviceId: string | null | undefined, t: (key: string, vars?: Record<string, string | number>) => string): string | null {
  if (!deviceId) return null;
  const win = /PHYSICALDRIVE(\d+)$/i.exec(deviceId);
  if (win) return t("hardwareFleet.diskNumber", { n: win[1] });
  return deviceId.replace(/^\/dev\//, "");
}

// States as coloured text (style guide: quiet by default, colour carries state)
const HEALTH_TEXT: Record<Health, string> = {
  healthy: "text-green-600 dark:text-green-500",
  warning: "text-amber-600 dark:text-amber-500",
  unhealthy: "text-red-600 dark:text-red-500",
  virtual: "text-muted-foreground",
  unknown: "text-muted-foreground",
};

// A disk with a problem: its line in the host row takes the colour of its status
const PROBLEM_TEXT: Partial<Record<Health, string>> = { warning: HEALTH_TEXT.warning, unhealthy: HEALTH_TEXT.unhealthy };

// A host's status is its worst disk's: a problem first, then what cannot be judged, then fine
const HEALTH_RANK: Record<Health, number> = { unhealthy: 4, warning: 3, unknown: 2, virtual: 1, healthy: 0 };

type FleetDisk = FleetHardware["physicalDisks"][number];

function diskType(disk: FleetDisk, t: (key: string) => string): string {
  const kind = disk.isVirtual ? t("hardwareFleet.virtual")
    : disk.isSsd === true ? "SSD" : disk.isSsd === false ? "HDD" : t("hardwareFleet.unknownType");
  const bus = hwText(disk.busType) ?? hwText(disk.interfaceType);
  return bus ? `${kind} (${bus})` : kind;
}

// Hosts with a problem disk come first (unhealthy, then warning); all others alphabetically
const PROBLEM_RANK: Partial<Record<Health, number>> = { unhealthy: 2, warning: 1 };

/** The disks grouped per host (one table row each): problem hosts first, then by hostname */
function disksByHost(disks: FleetDisk[]) {
  const hosts = new Map<string, { nodeId: string; hostname: string; disks: (FleetDisk & { state: Health })[] }>();
  for (const disk of disks) {
    const host = hosts.get(disk.nodeId) ?? { nodeId: disk.nodeId, hostname: disk.hostname, disks: [] };
    host.disks.push({ ...disk, state: disk.health ?? healthOf(disk.healthStatus, disk.isVirtual) });
    hosts.set(disk.nodeId, host);
  }
  return [...hosts.values()].map((host) => {
    const worst = host.disks.reduce<Health>((w, d) => (HEALTH_RANK[d.state] > HEALTH_RANK[w] ? d.state : w), "healthy");
    return { ...host, worst, totalGB: host.disks.reduce((sum, d) => sum + (d.sizeGB || 0), 0) };
  }).sort((a, b) => (PROBLEM_RANK[b.worst] ?? 0) - (PROBLEM_RANK[a.worst] ?? 0)
    || a.hostname.localeCompare(b.hostname, undefined, { sensitivity: "base" }));
}

export default function FleetHardwarePage() {
  const { t } = useI18n();
  const [data, setData] = useState<FleetHardware | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    async function fetchData() {
      try {
        const json = await apiClient.get<FleetHardware>(`/hardware/fleet`, { showErrorToast: false });
        if (json) {
          setData(json);
        } else {
          setError(t("hardwareFleet.loadError"));
        }
      } catch (err) {
        setError(t("hardwareFleet.loadError"));
      } finally {
        setLoading(false);
      }
    }
    fetchData();
  }, []);

  if (loading || error || !data) {
    return (
      <div className="p-6">
        <PageHeader title={t("hardwareFleet.title")} />
        {loading ? <p className="text-sm text-muted-foreground">{t("hardwareFleet.loading")}</p>
          : error ? <p role="alert" className="text-sm text-red-500">{error}</p>
          : <p className="text-sm text-muted-foreground">{t("hardwareFleet.noData")}</p>}
      </div>
    );
  }

  const storage = data.storage || { totalTB: 0, usedTB: 0, freeTB: 0, usedPercent: 0 };
  const pdh = { virtual: 0, ...(data.physicalDiskHealth || { healthy: 0, warning: 0, unhealthy: 0, unknown: 0 }) };
  const dt = { virtual: 0, ...(data.diskTypes || { ssd: 0, hdd: 0, unknown: 0 }) };
  const cpuTypes = data.cpuTypes || [];
  const physicalDisks = data.physicalDisks || [];
  const hosts = disksByHost(physicalDisks);
  const issues = data.issues || [];
  const usedTone = storage.usedPercent > 80 ? "bad" : storage.usedPercent > 60 ? "warn" : undefined;
  const count = (n: number, tone?: "good" | "bad" | "warn") => n > 0 ? <StateText tone={tone}>{n}</StateText> : <span className="text-muted-foreground">0</span>;

  const issueRow = (issue: FleetIssue, i: number) => (
    <TableRow key={i}>
      <TableCell className="w-6 pr-0">
        {issue.severity === "critical"
          ? <CircleX className="h-4 w-4 text-red-500" aria-label={t("hardwareFleet.severity.critical")} />
          : issue.severity === "info"
            ? <Info className="h-4 w-4 text-sky-500" aria-label={t("hardwareFleet.severity.info")} />
            : <CircleAlert className="h-4 w-4 text-amber-500" aria-label={t("hardwareFleet.severity.warning")} />}
      </TableCell>
      <TableCell><Link href={`/nodes/${issue.nodeId}#hardware`} className="text-primary hover:underline">{issue.hostname}</Link></TableCell>
      <TableCell className="whitespace-normal">{issueText(t, issue)}</TableCell>
    </TableRow>
  );

  return (
    <div className="p-6 space-y-10">
      <PageHeader title={t("hardwareFleet.title")} description={t("hardwareFleet.nodesRecorded", { count: data.nodeCount })} />

      {/* The fleet's numbers once, as groups of facts */}
      <Section title={t("hardwareFleet.summaryTitle")} icon={Server}>
        <FactGroups>
          <div className="space-y-9">
            <FactGroup title={t("hardwareFleet.totalStorage")} items={[
              [t("hardwareFleet.capacity"), `${storage.totalTB?.toFixed(1) || 0} TB`],
              [t("hardwareFleet.usedLabel"), <StateText key="u" tone={usedTone}>{t("hardwareFleet.used", { used: storage.usedTB?.toFixed(1) || 0, percent: storage.usedPercent || 0 })}</StateText>],
            ]} />
            <FactGroup title={t("hardwareFleet.cpuTypes")} items={cpuTypes.length
              ? cpuTypes.map((cpu): [string, React.ReactNode] => [cpu.name, t("hardwareFleet.cpuCount", { count: cpu.count })])
              : [[t("hardwareFleet.cpuTypes"), "0"]]} />
          </div>
          <div className="space-y-9">
            <FactGroup title={t("hardwareFleet.physicalDisks")} items={[
              [t("hardwareFleet.health.healthy"), count(pdh.healthy, "good")],
              [t("hardwareFleet.health.warning"), count(pdh.warning, "warn")],
              [t("hardwareFleet.health.unhealthy"), count(pdh.unhealthy, "bad")],
              [t("hardwareFleet.health.virtual"), pdh.virtual > 0 ? <span title={t("hardwareFleet.health.virtualHint")}>{pdh.virtual}</span> : null, t("hardwareFleet.health.virtualHint")],
              [t("hardwareFleet.health.unknown"), pdh.unknown > 0 ? String(pdh.unknown) : null],
            ]} />
            {/* how many disks of each kind */}
            <FactGroup title={t("hardwareFleet.diskTypes")} items={[
              ["SSD", String(dt.ssd)],
              ["HDD", String(dt.hdd)],
              [t("hardwareFleet.virtual"), dt.virtual > 0 ? String(dt.virtual) : null],
              [t("hardwareFleet.unknownType"), dt.unknown > 0 ? String(dt.unknown) : null],
            ]} />
          </div>
        </FactGroups>
      </Section>

      {issues.length > 0 && (
        <Section title={t("hardwareFleet.issues", { count: issues.length })} icon={AlertTriangle}>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-6 pr-0"><span className="sr-only">{t("hardwareFleet.status")}</span></TableHead>
                <TableHead>{t("hardwareFleet.host")}</TableHead>
                <TableHead>{t("hardwareFleet.issueColumn")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>{issues.slice(0, ISSUES_SHOWN).map(issueRow)}</TableBody>
          </Table>
          {issues.length > ISSUES_SHOWN && (
            <details className="mt-2">
              <summary className="cursor-pointer text-sm text-muted-foreground">{t("hardwareFleet.moreIssues", { count: issues.length - ISSUES_SHOWN })}</summary>
              <Table><TableBody>{issues.slice(ISSUES_SHOWN).map(issueRow)}</TableBody></Table>
            </details>
          )}
        </Section>
      )}

      <Section title={t("hardwareFleet.physicalDisksByHost", { count: physicalDisks.length, hosts: hosts.length })} icon={HardDrive}>
        {physicalDisks.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("hardwareFleet.noDisks")}</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("hardwareFleet.host")}</TableHead>
                <TableHead>{t("hardwareFleet.physicalDisks")}</TableHead>
                <TableHead className="text-right">{t("hardwareFleet.size")}</TableHead>
                <TableHead>{t("hardwareFleet.type")}</TableHead>
                <TableHead>{t("hardwareFleet.status")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {hosts.map((host) => {
                const types = [...new Set(host.disks.map((d) => diskType(d, t)))];
                const mixed = host.disks.some((d) => d.state !== host.worst);
                return (
                  <TableRow key={host.nodeId} className="align-top">
                    <TableCell>
                      <Link href={`/nodes/${host.nodeId}#hardware`} className="text-primary hover:underline">{host.hostname}</Link>
                    </TableCell>
                    <TableCell className="whitespace-normal">
                      <ul className="space-y-0.5">
                        {host.disks.map((disk, i) => (
                          <li key={i} className={PROBLEM_TEXT[disk.state] ?? ""}>
                            <span className="font-medium" title={disk.deviceId ?? undefined}>{deviceLabel(disk.deviceId, t) ?? "-"}</span>
                            <span className="text-muted-foreground"> · </span>{disk.model}
                            <span className="text-muted-foreground tabular-nums"> · {disk.sizeGB?.toFixed(0)} GB</span>
                            {mixed && disk.state !== "healthy" && disk.state !== "virtual" && (
                              <span className={`ml-2 text-xs ${HEALTH_TEXT[disk.state]}`}>{t(`hardwareFleet.health.${disk.state}`)}</span>
                            )}
                          </li>
                        ))}
                      </ul>
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{host.totalGB.toFixed(0)} GB</TableCell>
                    <TableCell>{types.join(", ")}</TableCell>
                    <TableCell>
                      <span className={HEALTH_TEXT[host.worst]} data-health={host.worst}
                        title={host.worst === "virtual" ? t("hardwareFleet.health.virtualHint") : undefined}>
                        {t(`hardwareFleet.health.${host.worst}`)}
                      </span>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </Section>
    </div>
  );
}
