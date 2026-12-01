"use client";

import { useTabParam } from "@/hooks/useTabParam";
import { useCallback, useEffect, useRef, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { AlertTriangle, CheckCircle2, GitCompare, Camera } from "lucide-react";
import { PageHeader } from "@/components/ui/PageHeader";
import { FactGroup, FactGroups, Section, StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { SearchSelect, type SearchOption } from "@/components/search-select";

/* eslint-disable @typescript-eslint/no-explicit-any -- snapshot contents are free-form agent JSON */
interface PostureSnapshot {
  id: string;
  nodeId: string;
  snapshotType: string;
  osInfo: Record<string, any>;
  installedPackages: any[];
  runningServices: any[];
  configSettings: Record<string, any>;
  openPorts: any[];
  createdAt: string;
}

interface PostureDiff {
  changes: { category: string; field?: string; name?: string; port?: string; change?: string; old?: any; new?: any; severity: string }[];
  totalChanges: number;
}
interface Comparison { baselineId?: string; baselineDate?: string; currentId?: string; currentDate?: string; diff?: PostureDiff }
interface PickedNode { id: string; node_id: string; hostname: string | null; os_name: string | null }
interface PickAnswer { nodes: PickedNode[]; total: number; matched: number }

const TABS = ["overview", "packages", "services", "config", "ports"] as const;
const SEVERITY_TEXT: Record<string, string> = {
  critical: "text-red-600 dark:text-red-500", high: "text-red-600 dark:text-red-500",
  medium: "text-amber-600 dark:text-amber-500", low: "text-muted-foreground",
};
// settings that are a risk when on, and the one that is good when on
const RISKY_WHEN_ON = new Set(["rdpEnabled", "smbV1Enabled", "guestAccount", "autoLogin"]);
const GOOD_WHEN_ON = new Set(["firewallEnabled"]);
// the agent's node ID is the key of the posture routes
const nodeOption = (n: PickedNode): SearchOption => ({ id: n.node_id, label: n.hostname || n.node_id, hint: n.os_name ?? undefined });

function show(val: unknown): string {
  if (Array.isArray(val)) return val.join(", ");
  if (val && typeof val === "object") return JSON.stringify(val);
  return String(val ?? "-");
}

export default function PosturePage() {
  const { t } = useI18n();
  const [hits, setHits] = useState<{ options: SearchOption[]; more: number }>({ options: [], more: 0 });
  const [chosen, setChosen] = useState<SearchOption | null>(null);
  const [snapshots, setSnapshots] = useState<PostureSnapshot[]>([]);
  const [comparison, setComparison] = useState<Comparison | null>(null);
  const [selectedSnapshot, setSelectedSnapshot] = useState<PostureSnapshot | null>(null);
  const [loading, setLoading] = useState(false);
  const [tab, setTab] = useTabParam<typeof TABS[number]>("overview", TABS);
  const seq = useRef(0);

  // the node picker searches the server (never loads the whole fleet)
  const search = useCallback((q: string) => {
    const mine = ++seq.current;
    apiClient.get<PickAnswer>(`/nodes/pick?limit=20&q=${encodeURIComponent(q.trim())}`, { showErrorToast: false })
      .then((res) => { if (res && mine === seq.current) setHits({ options: res.nodes.map(nodeOption), more: Math.max(0, res.matched - res.nodes.length) }); })
      .catch(() => undefined);
  }, []);

  const loadNode = useCallback(async (nodeId: string) => {
    setLoading(true);
    setSelectedSnapshot(null);
    setComparison(null);
    const [snapData, compData] = await Promise.all([
      apiClient.get<{ snapshots: PostureSnapshot[] }>(`/posture/snapshots/${encodeURIComponent(nodeId)}`, { showErrorToast: false }).catch(() => null),
      apiClient.get<Comparison>(`/posture/compare/${encodeURIComponent(nodeId)}`, { showErrorToast: false }).catch(() => null),
    ]);
    setSnapshots(snapData?.snapshots || []);
    setComparison(compData);
    setSelectedSnapshot(snapData?.snapshots?.[0] ?? null);
    setLoading(false);
  }, []);

  // the chosen node lives in the URL (?node=), so a reload or a shared link opens it again
  useEffect(() => {
    search("");
    const fromUrl = new URLSearchParams(window.location.search).get("node");
    if (fromUrl) {
      apiClient.get<PickAnswer>(`/nodes/pick?id=${encodeURIComponent(fromUrl)}`, { showErrorToast: false }).then((res) => {
        const n = res?.nodes?.[0];
        if (n) { setChosen(nodeOption(n)); loadNode(n.node_id); }
      }).catch(() => undefined);
    }
  }, [search, loadNode]);

  const choose = (id: string | null) => {
    const option = id ? hits.options.find((o) => o.id === id) ?? null : null;
    setChosen(option);
    const url = new URL(window.location.href);
    if (option) url.searchParams.set("node", option.id); else url.searchParams.delete("node");
    window.history.replaceState(window.history.state, "", url.pathname + url.search);
    if (option) loadNode(option.id); else { setSnapshots([]); setComparison(null); setSelectedSnapshot(null); search(""); }
  };

  const options = chosen && !hits.options.some((o) => o.id === chosen.id) ? [chosen, ...hits.options] : hits.options;
  const snap = selectedSnapshot;
  const config = Object.entries(snap?.configSettings ?? {}).filter(([k]) => !["firewallDetails", "localAdmins"].includes(k));
  const settingValue = (k: string, v: unknown) => typeof v === "boolean"
    ? <StateText tone={RISKY_WHEN_ON.has(k) && v ? "bad" : GOOD_WHEN_ON.has(k) ? (v ? "good" : "bad") : undefined}>{v ? t("posturePage.on") : t("posturePage.off")}</StateText>
    : show(v);

  return (
    <div className="p-6 space-y-10">
      <PageHeader title={t("posturePage.title")} description={t("posturePage.description")} />

      <div className="max-w-md">
        <SearchSelect options={options} value={chosen?.id ?? null} onChange={choose} onQuery={search} more={hits.more}
          label={t("posturePage.node")} placeholder={t("posturePage.chooseNode")} emptyText={t("posturePage.noNodeMatch")} />
      </div>

      {chosen && loading && <p className="text-sm text-muted-foreground">{t("common.loading")}</p>}

      {chosen && !loading && (
        <>
          <Section title={t("posturePage.driftTitle")} icon={GitCompare}>
            {!comparison?.diff ? (
              <p className="text-sm text-muted-foreground">{t("posturePage.noComparison")}</p>
            ) : comparison.diff.totalChanges === 0 ? (
              <p className="flex items-center gap-2 text-sm text-green-600 dark:text-green-500">
                <CheckCircle2 className="h-4 w-4" aria-hidden="true" />{t("posturePage.noDrift")}
              </p>
            ) : (
              <>
                <p role="status" className="mb-3 flex items-center gap-2 text-sm text-amber-600 dark:text-amber-500">
                  <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
                  {t("posturePage.drift", {
                    count: comparison.diff.totalChanges,
                    from: comparison.baselineDate ? formatDateTime(comparison.baselineDate) : "?",
                    to: comparison.currentDate ? formatDateTime(comparison.currentDate) : "?",
                  })}
                </p>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t("posturePage.severity")}</TableHead>
                      <TableHead>{t("posturePage.category")}</TableHead>
                      <TableHead>{t("posturePage.change")}</TableHead>
                      <TableHead>{t("posturePage.before")}</TableHead>
                      <TableHead>{t("posturePage.after")}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {comparison.diff.changes.map((c, i) => (
                      <TableRow key={i}>
                        <TableCell><span className={SEVERITY_TEXT[c.severity] ?? ""}>{c.severity}</span></TableCell>
                        <TableCell>{c.category}</TableCell>
                        <TableCell className="font-mono">{c.field ?? `${c.change ?? ""} ${c.name ?? c.port ?? ""}`.trim()}</TableCell>
                        <TableCell className="text-muted-foreground">{c.field ? show(c.old) : ""}</TableCell>
                        <TableCell>{c.field ? show(c.new) : ""}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </>
            )}
          </Section>

          <Section title={t("posturePage.snapshotTitle")} icon={Camera} action={snapshots.length > 0 ? (
            <label className="flex items-center gap-2 text-sm text-muted-foreground">{t("posturePage.snapshot")}
              <select className="h-8 rounded-md border bg-background px-2 text-sm text-foreground" value={snap?.id ?? ""}
                onChange={(e) => setSelectedSnapshot(snapshots.find((s) => s.id === e.target.value) ?? null)}>
                {snapshots.map((s) => <option key={s.id} value={s.id}>{formatDateTime(s.createdAt)} ({s.snapshotType})</option>)}
              </select>
            </label>
          ) : undefined}>
            {!snap ? (
              <p className="text-sm text-muted-foreground">{t("posturePage.noSnapshots")}</p>
            ) : (
              <div className="space-y-6">
                <Tabs value={tab} onValueChange={setTab}>
                  <TabsList variant="line">
                    <TabsTrigger value="overview">{t("posturePage.tabs.overview")}</TabsTrigger>
                    <TabsTrigger value="packages">{t("posturePage.tabs.packages")} <span className="text-muted-foreground">{snap.installedPackages?.length ?? 0}</span></TabsTrigger>
                    <TabsTrigger value="services">{t("posturePage.tabs.services")} <span className="text-muted-foreground">{snap.runningServices?.length ?? 0}</span></TabsTrigger>
                    <TabsTrigger value="config">{t("posturePage.tabs.config")}</TabsTrigger>
                    <TabsTrigger value="ports">{t("posturePage.tabs.ports")} <span className="text-muted-foreground">{snap.openPorts?.length ?? 0}</span></TabsTrigger>
                  </TabsList>
                </Tabs>

                {tab === "overview" && (
                  <FactGroups>
                    <FactGroup title={t("posturePage.system")} items={[
                      [t("posturePage.os"), snap.osInfo?.productName || snap.osInfo?.osPlatform || null],
                      [t("posturePage.build"), snap.osInfo?.buildNumber ? String(snap.osInfo.buildNumber) : null],
                      [t("posturePage.taken"), formatDateTime(snap.createdAt)],
                      [t("posturePage.packages"), String(snap.installedPackages?.length ?? 0)],
                      [t("posturePage.services"), t("posturePage.servicesValue", {
                        total: snap.runningServices?.length ?? 0,
                        running: snap.runningServices?.filter((s: any) => s.status === "Running").length ?? 0,
                      })],
                      [t("posturePage.ports"), String(snap.openPorts?.length ?? 0)],
                    ]} />
                    <FactGroup title={t("posturePage.securityConfig")} items={config.map(([k, v]): [string, React.ReactNode] => [k, settingValue(k, v)])} />
                  </FactGroups>
                )}

                {tab === "packages" && (
                  <Table>
                    <TableHeader><TableRow>
                      <TableHead>{t("posturePage.name")}</TableHead><TableHead>{t("posturePage.version")}</TableHead><TableHead>{t("posturePage.publisher")}</TableHead>
                    </TableRow></TableHeader>
                    <TableBody>
                      {(snap.installedPackages || []).map((p: any, i: number) => (
                        <TableRow key={i}><TableCell>{p.name || String(p)}</TableCell><TableCell className="font-mono">{p.version || ""}</TableCell><TableCell className="text-muted-foreground">{p.publisher || ""}</TableCell></TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}

                {tab === "services" && (
                  <Table>
                    <TableHeader><TableRow>
                      <TableHead>{t("posturePage.name")}</TableHead><TableHead>{t("posturePage.displayName")}</TableHead><TableHead>{t("posturePage.state")}</TableHead><TableHead>{t("posturePage.startType")}</TableHead>
                    </TableRow></TableHeader>
                    <TableBody>
                      {(snap.runningServices || []).map((s: any, i: number) => (
                        <TableRow key={i}>
                          <TableCell className="font-mono">{s.name || String(s)}</TableCell>
                          <TableCell>{s.displayName || ""}</TableCell>
                          <TableCell><StateText tone={s.status === "Running" ? "good" : undefined}>{s.status || "?"}</StateText></TableCell>
                          <TableCell>{s.startType || ""}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}

                {tab === "config" && (
                  <FactGroup wrap title={t("posturePage.allSettings")} items={Object.entries(snap.configSettings || {}).map(([k, v]): [string, React.ReactNode] => [k, show(v)])} />
                )}

                {tab === "ports" && (
                  <Table>
                    <TableHeader><TableRow>
                      <TableHead>{t("posturePage.port")}</TableHead><TableHead>{t("posturePage.protocol")}</TableHead><TableHead>{t("posturePage.address")}</TableHead>
                    </TableRow></TableHeader>
                    <TableBody>
                      {(snap.openPorts || []).map((p: any, i: number) => (
                        <TableRow key={i}><TableCell className="font-mono">{p.port}</TableCell><TableCell>{p.protocol}</TableCell><TableCell>{p.address}</TableCell></TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </div>
            )}
          </Section>
        </>
      )}
    </div>
  );
}
