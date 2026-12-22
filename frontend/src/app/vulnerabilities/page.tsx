"use client";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Bug, CheckCircle2, ChevronDown, ChevronRight, Clock, ExternalLink, Loader2, Monitor, Package, RefreshCw, ShieldX, XCircle, AlertTriangle, Ban } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { formatDateTime } from "@/lib/format";
import { useRelativeAge } from "@/components/node-vulnerabilities";
import { useI18n } from "@/lib/i18n-context";
import { useAuth } from "@/lib/auth-context";
import { VulnerabilitySummaryFreshness } from "@/components/vulnerability-summary-freshness";
import { CvssScore, ScanStatusBanner, UpdateCves, UpdateNodes, nodeVulnerabilitiesHref, type ScanStatus } from "@/components/node-vulnerabilities";
import { CveLookup } from "@/components/cve-lookup";
import { LoadingSpinner } from "@/components/ui-components";
import { OsvCacheCard } from "@/components/OsvCacheCard";
import { cveSourceUrl, type CveSource } from "@/components/cve-link";
import { CoverageLine, KevBadge, StaleFeedsLine, VulnerabilityFeedsCard, type Coverage, type KevEntry, type StaleFeed } from "@/components/vulnerability-reliability";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";
import { FactGroup, FactGroups, Section } from "@/components/ui/facts";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { BusyButton } from "@/components/ui/busy-button";

interface VulnerabilitySummary {
  severity_counts: Record<string, number>;
  affected_nodes: number;
  top_cves: Array<{
    cve_id: string;
    software_name: string;
    cvss_score: number | null;
    cvss_vector?: string | null;
    severity: string;
    description: string;
    affected_nodes: number;
    kev?: KevEntry | null;
    source?: CveSource;
    osv_id?: string | null;
  }>;
  last_scan: string | null;
  /** OS releases the scan cannot check, with their number of nodes */
  not_scanned?: Array<{ os: string | null; nodes: number }>;
  total_vulnerabilities: number;
  running_scan: ScanStatus["running_scan"];
  last_completed_scan: ScanStatus["last_completed_scan"];
  /** The numbers come from the vulnerability cache, as of refreshed_at */
  cache?: { refreshed_at: string | null; refreshing: boolean; pending_nodes: number };
  /** checked share of the fleet's software (stored, refreshed hourly) and the stale feeds */
  coverage?: { fleet: (Coverage & { day: string; nodes: number }) | null; counted_at: string | null; by_os: Array<Coverage & { scope: string; nodes: number }> };
  stale_feeds?: StaleFeed[];
}

const NODE_PAGE = 100;

interface NodeVulnInfo {
  id: string;
  hostname: string;
  os_type: string;
  last_seen: string | null;
  total_vulns: number;
  critical: number;
  high: number;
  medium: number;
  low: number;
  max_cvss: number | null;
  max_severity: string | null;
  affected_software_count: number;
  /** software versions of the node the last scan did not check */
  not_checked?: number;
  max_cvss_cve?: string | null;
  max_cvss_unit?: string | null;
  max_cvss_severity?: string | null;
  max_cvss_vector?: string | null;
  /** open CVEs in CISA's KEV catalog */
  kev_count?: number;
}

interface SoftwareVulnInfo {
  software_name: string;
  software_version: string;
  vuln_count: number;
  max_cvss: number | null;
  max_cvss_vector?: string | null;
  max_severity: string | null;
  critical: number;
  high: number;
  affected_nodes: number;
}

/** Vulnerable updates the nodes are offered an update for now (GET /vulnerabilities/fix-offered) */
interface FixOffered {
  nodes: number;
  updates: number;
  software: Array<SoftwareVulnInfo & { update_offered_nodes: number }>;
}

interface ScanHistory {
  id: number;
  started_at: string;
  completed_at: string | null;
  packages_scanned: number;
  osv_cached?: number | null;
  osv_downloaded?: number | null;
  cache_refresh?: boolean;
  vulnerabilities_found: number;
  critical_count: number;
  high_count: number;
  status: string;
  error_message: string | null;
}

/** "6 min 44 s" between two timestamps. */
function formatDuration(start: string, end: string): string {
  const seconds = Math.max(0, (new Date(end).getTime() - new Date(start).getTime()) / 1000);
  if (seconds < 60) return `${seconds < 10 ? seconds.toFixed(1) : Math.round(seconds)} s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ${Math.round(seconds % 60)} s`;
  return `${Math.floor(seconds / 3600)} h ${Math.round((seconds % 3600) / 60)} min`;
}

// "overview" was a tab of its own; its facts are the summary above the tabs now, its lists the tabs
const TABS = ["nodes", "software", "cves", "scans"] as const;
type Tab = typeof TABS[number];

/** Severities as coloured text, as on the node page: critical red, high amber, the rest quiet (docs/UI-STYLE.md) */
const SEVERITY_TEXT: Record<string, string> = {
  CRITICAL: "text-red-500", HIGH: "text-amber-500", MEDIUM: "", LOW: "text-muted-foreground", UNKNOWN: "text-muted-foreground",
};

/** The worst severity: the named one, else from the CVSS score; none of both is unknown, not low. */
function worstSeverity(severity: string | null | undefined, cvss: number | null | undefined): string {
  const named = severity && severity.toUpperCase() !== "UNKNOWN" ? severity.toUpperCase() : null;
  if (named) return named;
  if (cvss == null) return "UNKNOWN";
  return cvss >= 9 ? "CRITICAL" : cvss >= 7 ? "HIGH" : cvss >= 4 ? "MEDIUM" : "LOW";
}

const SCAN_STATE: Record<string, { icon: typeof CheckCircle2; tone: string; key: string }> = {
  completed: { icon: CheckCircle2, tone: "text-green-500", key: "statusCompleted" },
  running: { icon: Loader2, tone: "text-blue-400", key: "statusRunning" },
  partial: { icon: AlertTriangle, tone: "text-amber-500", key: "statusPartial" },
  cancelled: { icon: Ban, tone: "text-muted-foreground", key: "statusCancelled" },
  failed: { icon: XCircle, tone: "text-red-500", key: "statusFailed" },
};

export default function VulnerabilitiesPage() {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const canScan = hasPermission("settings:write"); // POST /vulnerabilities/scan
  const router = useRouter();
  const p = (key: string, params?: Record<string, string | number>) => t(`vulnerabilitiesPage.${key}`, params);
  const formatRelative = useRelativeAge();
  const sev = (severity: string) => t(`nodes.vulnerabilities.severity.${severity.toLowerCase()}`);
  const [summary, setSummary] = useState<VulnerabilitySummary | null>(null);
  const [nodeVulns, setNodeVulns] = useState<NodeVulnInfo[]>([]);
  // The node list comes in pages (largest first); "Show more" asks for the next page too.
  const [nodeTotal, setNodeTotal] = useState(0);
  const nodeLimit = useRef(NODE_PAGE);
  const [softwareVulns, setSoftwareVulns] = useState<SoftwareVulnInfo[]>([]);
  const [scans, setScans] = useState<ScanHistory[]>([]);
  const [loading, setLoading] = useState(true);
  const [scanning, setScanning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<Tab>("nodes");
  const [expandedSoftware, setExpandedSoftware] = useState<string | null>(null);
  // Updates tab: the most CVEs, or only those the nodes are offered an update for (?view=offered)
  const [updatesView, setUpdatesView] = useState<"cves" | "offered">("cves");
  const [fixOffered, setFixOffered] = useState<FixOffered | null>(null);
  // Nodes tab: only the nodes with critical / high CVEs (?severity=, from the dashboard and the summary)
  const [nodeSeverity, setNodeSeverity] = useState<"critical" | "high" | null>(null);
  const severityQuery = nodeSeverity ? `&severity=${nodeSeverity}` : "";
  const [lookedUpCve, setLookedUpCve] = useState<string | null>(null);
  const [urlRestored, setUrlRestored] = useState(false);

  // Tab, open update and looked-up CVE live in the URL (?tab=software&software=…, ?cve=…), so "Back" from a node page returns to them.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const tab = params.get("tab");
    if (tab && (TABS as readonly string[]).includes(tab)) setActiveTab(tab as Tab);
    setExpandedSoftware(params.get("software"));
    if (params.get("view") === "offered") setUpdatesView("offered");
    setLookedUpCve(params.get("cve"));
    const severity = params.get("severity");
    setNodeSeverity(severity === "critical" || severity === "high" ? severity : null);
    setUrlRestored(true);
  }, []);
  useEffect(() => {
    if (!urlRestored) return;
    const params = new URLSearchParams();
    params.set("tab", activeTab);
    if (activeTab === "nodes" && nodeSeverity) params.set("severity", nodeSeverity);
    if (activeTab === "software" && updatesView === "offered") params.set("view", "offered");
    if (activeTab === "software" && expandedSoftware) params.set("software", expandedSoftware);
    if (lookedUpCve) params.set("cve", lookedUpCve);
    const query = params.toString();
    window.history.replaceState(null, "", query ? `?${query}` : window.location.pathname);
  }, [urlRestored, activeTab, expandedSoftware, lookedUpCve, nodeSeverity, updatesView]);

  // What the nodes are offered changes when they report their update lists (about hourly): on load
  // and every five minutes, not with every refresh of the numbers (0.6 s at 10,000 nodes).
  useEffect(() => {
    const load = async () => {
      const res = await apiClient.get<FixOffered>(`/vulnerabilities/fix-offered?limit=50`, { showErrorToast: false });
      if (res) setFixOffered(res);
    };
    load();
    const interval = setInterval(load, 300000);
    return () => clearInterval(interval);
  }, []);

  const fetchData = async () => {
    try {
      const [summaryRes, nodesRes, softwareRes, scansRes] = await Promise.all([
        apiClient.get<VulnerabilitySummary>(`/vulnerabilities/summary`, { showErrorToast: false }),
        apiClient.get<{ nodes: NodeVulnInfo[]; total: number }>(`/vulnerabilities/by-node?limit=${nodeLimit.current}${severityQuery}`, { showErrorToast: false }),
        apiClient.get<{ software: SoftwareVulnInfo[] }>(`/vulnerabilities/by-software`, { showErrorToast: false }),
        apiClient.get<{ scans: ScanHistory[] }>(`/vulnerabilities/scans?limit=5`, { showErrorToast: false }),
      ]);
      if (summaryRes) setSummary(summaryRes);
      if (nodesRes) { setNodeVulns(nodesRes.nodes || []); setNodeTotal(nodesRes.total ?? 0); }
      if (softwareRes) setSoftwareVulns(softwareRes.software || []);
      if (scansRes) setScans(scansRes.scans || []);
    } catch {
      setError(p("errorLoad"));
    } finally {
      setLoading(false);
    }
  };

  // Refresh faster while a scan runs, so its progress and the growing results stay visible.
  const scanRunning = !!summary?.running_scan;
  useEffect(() => {
    if (!urlRestored) return; // the severity from the URL first
    fetchData();
    const interval = setInterval(fetchData, scanRunning ? 10000 : 30000);
    return () => clearInterval(interval);
  }, [scanRunning, urlRestored, nodeSeverity]); // eslint-disable-line react-hooks/exhaustive-deps

  const showMoreNodes = async () => {
    nodeLimit.current = Math.min(nodeLimit.current + NODE_PAGE, 1000);
    const res = await apiClient.get<{ nodes: NodeVulnInfo[]; total: number }>(
      `/vulnerabilities/by-node?limit=${nodeLimit.current}${severityQuery}`, { showErrorToast: false });
    if (res) { setNodeVulns(res.nodes || []); setNodeTotal(res.total ?? 0); }
  };

  const filterNodes = (severity: "critical" | "high" | null) => {
    nodeLimit.current = NODE_PAGE;
    setNodeSeverity(severity);
    setActiveTab("nodes");
  };

  const startScan = async (body: Record<string, unknown>) => {
    setScanning(true);
    try {
      const res = await apiClient.post(`/vulnerabilities/scan`, body, { showErrorToast: false });
      if (res) setTimeout(fetchData, 2000);
      else setError(p("errorScan"));
    } catch {
      setError(p("errorScan"));
    } finally {
      setScanning(false);
    }
  };
  const triggerScan = () => startScan({});
  // A scan that ignores the OSV cache and downloads every advisory again (OsvCacheCard).
  const triggerFullScan = () => startScan({ refresh_cache: true });

  const stopScan = async (scanId: number) => {
    try {
      await apiClient.post(`/vulnerabilities/scans/${scanId}/cancel`, {}, { showErrorToast: false });
    } catch {
      setError(p("errorStop"));
    }
    fetchData();
  };

  const lookUp = (cve: string) => {
    setLookedUpCve(cve);
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  if (loading) {
    return <div className="flex items-center justify-center h-64"><LoadingSpinner /></div>;
  }

  const counts = summary?.severity_counts ?? {};
  const lastScan = summary?.last_completed_scan;
  const severityRow = (severity: "CRITICAL" | "HIGH" | "MEDIUM" | "LOW"): [string, React.ReactNode] => {
    const value = counts[severity] || 0;
    const text = <span className={value > 0 ? SEVERITY_TEXT[severity] : "text-muted-foreground"}>{value}</span>;
    // critical and high open the nodes that have them
    const filter = severity === "CRITICAL" ? "critical" : severity === "HIGH" ? "high" : null;
    return [sev(severity), filter && value > 0
      ? <button type="button" onClick={() => filterNodes(filter)} className="hover:underline" title={p("onlySeverity", { severity: sev(severity) })}>{text}</button>
      : text];
  };

  return (
    <div className="p-6 space-y-10">
      <PageHeader
        title={p("title")}
        description={p("description")}
        actions={canScan ? (
          <BusyButton size="sm" variant="outline" onAction={triggerScan} disabled={scanning || scanRunning}>
            <RefreshCw className={scanning ? "animate-spin" : ""} aria-hidden="true" />
            {scanning ? p("scanning") : p("scan")}
          </BusyButton>
        ) : undefined}
      />

      {error && <p role="alert" className="text-sm text-red-500">{error}</p>}
      <ScanStatusBanner status={summary} onStop={stopScan} onlyNotable />

      {/* releases the scan cannot check: their nodes show no CVEs, which does not mean they are clean */}
      {(summary?.not_scanned?.length ?? 0) > 0 && (
        <p role="status" className="flex items-start gap-2 text-sm text-amber-600 dark:text-amber-500">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          {p("notScanned", { releases: summary!.not_scanned!.map((r) => p(r.nodes === 1 ? "notScannedOne" : "notScannedMany", { os: r.os ?? "-", count: r.nodes })).join(", ") })}
        </p>
      )}

      {/* a feed the findings come from is out of date */}
      <StaleFeedsLine feeds={summary?.stale_feeds} />

      {/* The fleet's numbers once: CVEs by severity, how many nodes, how current */}
      <Section title={p("summaryTitle")} icon={Bug} action={
        <VulnerabilitySummaryFreshness
          asOf={summary?.cache?.refreshed_at}
          scanCompletedAt={lastScan?.completed_at}
          refreshing={summary?.cache?.refreshing}
          pendingNodes={summary?.cache?.pending_nodes}
          onRefreshed={fetchData}
        />
      }>
        <FactGroups>
          <FactGroup title={p("cvesBySeverity")} items={[
            severityRow("CRITICAL"), severityRow("HIGH"), severityRow("MEDIUM"), severityRow("LOW"),
          ]} />
          <div className="space-y-9">
          <FactGroup title={p("fixesGroup")} items={[
            [p("updateOffered"), fixOffered === null ? "…" : fixOffered.nodes === 0
              ? <span className="text-muted-foreground">{p("noOffered")}</span>
              : <button type="button" className="text-green-500 hover:underline" onClick={() => { setUpdatesView("offered"); setActiveTab("software"); }}>
                  {p("updateOfferedValue", { nodes: fixOffered.nodes, updates: fixOffered.updates })}
                </button>, p("updateOfferedHelp")],
          ]} />
          <FactGroup title={p("fleetGroup")} items={[
            [p("affectedNodes"), String(summary?.affected_nodes ?? 0)],
            [p("lastScanLabel"), lastScan?.completed_at
              ? <>{formatDateTime(lastScan.completed_at)} <span className="text-muted-foreground">({formatRelative(lastScan.completed_at)})</span></>
              : p("noScans")],
          ]} />
          </div>
        </FactGroups>
        {/* checked: n of m software versions, by source; per OS in the tooltip */}
        <div className="mt-4" title={(summary?.coverage?.by_os ?? []).map((o) => `${o.scope.slice(3)}: ${o.checked}/${o.total} (${o.percent ?? 0}%)`).join("\n")}>
          <CoverageLine coverage={summary?.coverage?.fleet} reviewLink />
        </div>
        {/* one search line under the numbers; its answer opens below it */}
        <div className="mt-6">
          <CveLookup cve={lookedUpCve} onCveChange={setLookedUpCve} lastScan={lastScan} />
        </div>
      </Section>

      <div>
        <Tabs value={activeTab} onValueChange={(value) => setActiveTab(value as Tab)}>
          <TabsList variant="line" aria-label={p("title")}
            className="flex w-full flex-wrap justify-start gap-x-1 gap-y-0 border-b p-0 group-data-[orientation=horizontal]/tabs:h-auto [&>[data-slot=tabs-trigger]]:flex-none">
            <TabsTrigger value="nodes"><Monitor aria-hidden="true" />{p("tabNodes")} <span className="text-muted-foreground">{summary?.affected_nodes ?? nodeTotal}</span></TabsTrigger>
            <TabsTrigger value="software"><Package aria-hidden="true" />{p("tabSoftware")}</TabsTrigger>
            <TabsTrigger value="cves"><ShieldX aria-hidden="true" />{p("tabCves")}</TabsTrigger>
            <TabsTrigger value="scans"><Clock aria-hidden="true" />{p("tabScans")}</TabsTrigger>
          </TabsList>
        </Tabs>

        <div className="mt-4">
          {/* Nodes: one row per node, most CVEs first; a row opens the node's Vulnerabilities tab */}
          {activeTab === "nodes" && (
            <div className="space-y-3">
              {nodeSeverity && (
                <button
                  type="button"
                  onClick={() => filterNodes(null)}
                  className="inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs text-muted-foreground hover:text-foreground"
                  title={p("showAllNodes")}
                >
                  {p("onlySeverity", { severity: sev(nodeSeverity) })} <span aria-hidden>×</span>
                </button>
              )}
              {nodeVulns.length === 0 ? (
                <p className="text-sm text-muted-foreground">{p("noNodes")}</p>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{p("colNode")}</TableHead>
                      <TableHead>{p("colOs")}</TableHead>
                      <TableHead className="text-right">{p("cves")}</TableHead>
                      <TableHead>{p("colBySeverity")}</TableHead>
                      <TableHead className="text-right">{p("colUpdates")}</TableHead>
                      <TableHead>{p("maxCvss")}</TableHead>
                      <TableHead>{p("colLastSeen")}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {nodeVulns.map((node) => {
                      const worst = worstSeverity(node.max_severity, node.max_cvss);
                      const href = nodeVulnerabilitiesHref(node.id);
                      return (
                        <TableRow key={node.id} className="cursor-pointer" onClick={() => router.push(href)}>
                          <TableCell className="font-medium">
                            <Link href={href} onClick={(e) => e.stopPropagation()} className="hover:underline">{node.hostname}</Link>
                            {(node.kev_count ?? 0) > 0 && <span className="ml-2"><KevBadge count={node.kev_count} /></span>}
                            {(node.not_checked ?? 0) > 0 && (
                              <span className="block text-xs font-normal text-muted-foreground">{p("notCheckedCount", { count: node.not_checked ?? 0 })}</span>
                            )}
                          </TableCell>
                          <TableCell className="text-muted-foreground">{node.os_type || "-"}</TableCell>
                          <TableCell className={`text-right font-mono ${SEVERITY_TEXT[worst] ?? ""}`}>{node.total_vulns}</TableCell>
                          <TableCell>
                            <span className="inline-flex flex-wrap gap-x-1.5 text-xs">
                              {(["CRITICAL", "HIGH", "MEDIUM", "LOW"] as const).filter((s) => node[s.toLowerCase() as "critical"] > 0).map((s, i) => (
                                <Link key={s} href={nodeVulnerabilitiesHref(node.id, { severity: s })} onClick={(e) => e.stopPropagation()}
                                  className={`hover:underline ${SEVERITY_TEXT[s]}`}>
                                  {i > 0 && <span className="text-muted-foreground">· </span>}{node[s.toLowerCase() as "critical"]} {sev(s)}
                                </Link>
                              ))}
                            </span>
                          </TableCell>
                          <TableCell className="text-right">{node.affected_software_count}</TableCell>
                          <TableCell className="whitespace-nowrap">
                            <span className="font-mono"><CvssScore score={node.max_cvss} vector={node.max_cvss_vector} /></span>
                            {node.max_cvss != null && node.max_cvss_cve && (
                              <Link href={nodeVulnerabilitiesHref(node.id, { cve: node.max_cvss_cve })} onClick={(e) => e.stopPropagation()}
                                className="ml-2 font-mono text-xs text-blue-400 hover:underline"
                                title={p("maxCvssSource", {
                                  version: (node.max_cvss_vector || "").match(/^CVSS:([0-9.]+)/)?.[1] ?? "?",
                                  vector: (node.max_cvss_vector || "").replace(/^CVSS:[0-9.]+\//, ""),
                                  rating: sev(node.max_cvss_severity || "unknown"),
                                })}>
                                {node.max_cvss_cve}
                              </Link>
                            )}
                          </TableCell>
                          <TableCell className="text-muted-foreground whitespace-nowrap">{node.last_seen ? formatDateTime(node.last_seen) : "-"}</TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              )}
              {nodeTotal > nodeVulns.length && nodeVulns.length < 1000 && (
                <Button variant="outline" size="sm" onClick={showMoreNodes}>
                  {p("showMoreNodes", { count: Math.min(NODE_PAGE, nodeTotal - nodeVulns.length), remaining: nodeTotal - nodeVulns.length })}
                </Button>
              )}
            </div>
          )}

          {/* Updates: the 20 with the most CVEs; a row opens its CVEs and the nodes it is installed on */}
          {activeTab === "software" && (
            <div className="space-y-3">
              <Tabs value={updatesView} onValueChange={(value) => { setUpdatesView(value as "cves" | "offered"); setExpandedSoftware(null); }}>
                <TabsList aria-label={p("tabSoftware")}>
                  <TabsTrigger value="cves">{p("viewMostCves")}</TabsTrigger>
                  <TabsTrigger value="offered">{p("viewOffered")} <span className="text-muted-foreground">{fixOffered?.updates ?? ""}</span></TabsTrigger>
                </TabsList>
              </Tabs>
              <p className="text-sm text-muted-foreground">{updatesView === "offered" ? p("offeredHint") : p("updatesHint")}</p>
              {(updatesView === "offered" ? fixOffered?.software ?? [] : softwareVulns).length === 0 ? (
                <p className="text-sm text-muted-foreground">{updatesView === "offered" ? p("noOffered") : p("noVulnerablePackages")}</p>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{p("colUpdate")}</TableHead>
                      <TableHead className="text-right">{p("cves")}</TableHead>
                      <TableHead title={p("colBySeverityHelp")} className="cursor-help underline decoration-dotted underline-offset-4">{p("colBySeverity")}</TableHead>
                      <TableHead title={p("maxCvssHelp")} className="cursor-help underline decoration-dotted underline-offset-4">{p("maxCvss")}</TableHead>
                      <TableHead className="text-right">{p("nodes")}</TableHead>
                      {updatesView === "offered" && (
                        <TableHead title={p("colOfferedHelp")} className="cursor-help text-right underline decoration-dotted underline-offset-4">{p("colOffered")}</TableHead>
                      )}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {(updatesView === "offered" ? fixOffered?.software ?? [] : softwareVulns).map((sw) => {
                      const key = `${sw.software_name}|${sw.software_version}`;
                      const expanded = expandedSoftware === key;
                      const worst = worstSeverity(sw.max_severity, sw.max_cvss);
                      const Chevron = expanded ? ChevronDown : ChevronRight;
                      const others = sw.vuln_count - sw.critical - sw.high;
                      return [
                        <TableRow key={key} className="cursor-pointer" onClick={() => setExpandedSoftware(expanded ? null : key)} aria-expanded={expanded}>
                          <TableCell>
                            <span className="inline-flex items-center gap-2">
                              <Chevron className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                              <span className="font-medium">{sw.software_name}</span>
                              <span className="text-muted-foreground">{sw.software_version}</span>
                            </span>
                          </TableCell>
                          <TableCell className={`text-right font-mono ${SEVERITY_TEXT[worst] ?? ""}`}>{sw.vuln_count}</TableCell>
                          <TableCell>
                            <span className="inline-flex flex-wrap gap-x-1.5 text-xs">
                              {sw.critical > 0 && <span className={SEVERITY_TEXT.CRITICAL}>{sw.critical} {sev("critical")}</span>}
                              {sw.high > 0 && <span className={SEVERITY_TEXT.HIGH}>{sw.critical > 0 && <span className="text-muted-foreground">· </span>}{sw.high} {sev("high")}</span>}
                              {sw.critical + sw.high === 0 && <span className={SEVERITY_TEXT[worst] ?? ""}>{sev(worst)}</span>}
                              {sw.critical + sw.high > 0 && others > 0 && <span className="text-muted-foreground">· {p("othersCount", { count: others })}</span>}
                            </span>
                          </TableCell>
                          <TableCell className="font-mono"><CvssScore score={sw.max_cvss} vector={sw.max_cvss_vector} /></TableCell>
                          <TableCell className="text-right">{sw.affected_nodes}</TableCell>
                          {updatesView === "offered" && (
                            <TableCell className="text-right text-green-500" data-testid="update-offered-nodes"
                              title={p("offeredOf", { offered: (sw as SoftwareVulnInfo & { update_offered_nodes?: number }).update_offered_nodes ?? 0, nodes: sw.affected_nodes })}>
                              {(sw as SoftwareVulnInfo & { update_offered_nodes?: number }).update_offered_nodes ?? 0}
                            </TableCell>
                          )}
                        </TableRow>,
                        expanded && (
                          <TableRow key={`${key}-open`} className="hover:bg-transparent">
                            <TableCell colSpan={updatesView === "offered" ? 6 : 5} className="whitespace-normal">
                              <div className="space-y-8 py-2 pl-6">
                                <UpdateCves unit={sw.software_name} version={sw.software_version} affectedNodes={sw.affected_nodes} />
                                <UpdateNodes unit={sw.software_name} version={sw.software_version} />
                              </div>
                            </TableCell>
                          </TableRow>
                        ),
                      ];
                    })}
                  </TableBody>
                </Table>
              )}
            </div>
          )}

          {/* Top CVEs: the critical and high CVEs on the most nodes; a row looks the CVE up across the fleet */}
          {activeTab === "cves" && (
            (summary?.top_cves?.length ?? 0) === 0 ? (
              <p className="text-sm text-muted-foreground">{p("noCritical")}</p>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{t("nodes.vulnerabilities.cve")}</TableHead>
                    <TableHead>{p("colSeverity")}</TableHead>
                    <TableHead>CVSS</TableHead>{/* i18n-ignore */}
                    <TableHead>{p("colUpdate")}</TableHead>
                    <TableHead className="text-right">{p("nodes")}</TableHead>
                    <TableHead>{p("colDescription")}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {summary!.top_cves.map((cve) => {
                    const severity = worstSeverity(cve.severity, cve.cvss_score);
                    return (
                      <TableRow key={`${cve.cve_id}-${cve.software_name}`} className="cursor-pointer" onClick={() => lookUp(cve.cve_id)}>
                        <TableCell className="font-mono whitespace-nowrap">
                          <button type="button" className="text-blue-400 hover:underline" title={p("lookUpHint")}
                            onClick={(e) => { e.stopPropagation(); lookUp(cve.cve_id); }}>{cve.cve_id}</button>
                          <a href={cveSourceUrl(cve.cve_id, cve.source, cve.osv_id)} target="_blank" rel="noopener noreferrer" data-cve-source={cve.source || "nvd"}
                            onClick={(e) => e.stopPropagation()} className="ml-1.5 inline-flex text-muted-foreground hover:text-foreground"
                            aria-label={t(`cveLinks.source.${cve.source || "nvd"}`)}>
                            <ExternalLink className="size-3" aria-hidden="true" />
                          </a>
                          {cve.kev && <span className="ml-2"><KevBadge entry={cve.kev} /></span>}
                        </TableCell>
                        <TableCell className={SEVERITY_TEXT[severity] ?? ""}>{sev(severity)}</TableCell>
                        <TableCell className="font-mono"><CvssScore score={cve.cvss_score} vector={cve.cvss_vector} /></TableCell>
                        <TableCell>{cve.software_name}</TableCell>
                        <TableCell className="text-right">{cve.affected_nodes}</TableCell>
                        <TableCell className="max-w-md truncate text-muted-foreground" title={cve.description}>{cve.description}</TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            )
          )}

          {/* Scans: the last five, then the OSV advisory cache they use */}
          {activeTab === "scans" && (
            <div className="space-y-10">
              {scans.length === 0 ? (
                <div className="flex items-center gap-3">
                  <p className="text-sm text-muted-foreground">{p("noScans")}</p>
                  {canScan && <BusyButton onAction={triggerScan} size="sm" variant="outline">{p("firstScan")}</BusyButton>}
                </div>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{p("started")}</TableHead>
                      <TableHead className="text-right">{p("duration")}</TableHead>
                      <TableHead>{p("status")}</TableHead>
                      <TableHead>{p("osvColumn")}</TableHead>
                      <TableHead className="text-right">{p("packages")}</TableHead>
                      <TableHead className="text-right">{p("found")}</TableHead>
                      <TableHead className="text-right">{sev("critical")}</TableHead>
                      <TableHead className="text-right">{sev("high")}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {scans.map((scan) => {
                      const state = SCAN_STATE[scan.status] ?? SCAN_STATE.failed;
                      const Icon = state.icon;
                      const message = ["failed", "partial", "cancelled"].includes(scan.status) && scan.error_message;
                      return [
                        <TableRow key={scan.id}>
                          <TableCell className="whitespace-nowrap">{formatDateTime(scan.started_at)}</TableCell>
                          <TableCell className="text-right whitespace-nowrap" title={scan.completed_at ? p("endedAt", { time: formatDateTime(scan.completed_at) }) : undefined}>
                            {scan.completed_at ? formatDuration(scan.started_at, scan.completed_at) : scan.status === "running" ? "…" : "-"}
                          </TableCell>
                          <TableCell>
                            <span className={`inline-flex items-center gap-1.5 ${state.tone}`}>
                              <Icon className={`size-3.5 shrink-0 ${scan.status === "running" ? "animate-spin" : ""}`} aria-hidden="true" />{p(state.key)}
                            </span>
                          </TableCell>
                          <TableCell className="whitespace-nowrap" data-testid="scan-osv">
                            {scan.osv_downloaded != null && (
                              <span className="text-muted-foreground">{p("osvCounts", { downloaded: scan.osv_downloaded, cached: scan.osv_cached ?? 0 })}</span>
                            )}
                            {(scan.cache_refresh || (scan.osv_downloaded ?? 0) > 0 && (scan.osv_cached ?? 0) === 0) && (
                              <span className="ml-2 text-blue-400" title={p("cacheRebuiltHint")}>
                                {scan.cache_refresh ? p("withoutCache") : p("cacheRebuilt")}
                              </span>
                            )}
                          </TableCell>
                          <TableCell className="text-right">{scan.packages_scanned}</TableCell>
                          <TableCell className="text-right">{scan.vulnerabilities_found}</TableCell>
                          <TableCell className={`text-right ${scan.critical_count > 0 ? SEVERITY_TEXT.CRITICAL : "text-muted-foreground"}`}>{scan.critical_count}</TableCell>
                          <TableCell className={`text-right ${scan.high_count > 0 ? SEVERITY_TEXT.HIGH : "text-muted-foreground"}`}>{scan.high_count}</TableCell>
                        </TableRow>,
                        message && (
                          <TableRow key={`${scan.id}-message`} className="hover:bg-transparent">
                            <TableCell colSpan={8} className={`whitespace-normal ${state.tone}`}>{message}</TableCell>
                          </TableRow>
                        ),
                      ];
                    })}
                  </TableBody>
                </Table>
              )}
              <VulnerabilityFeedsCard />
              <OsvCacheCard scanRunning={scanRunning} onFullScan={triggerFullScan} />
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
