"use client";
import { apiClient } from "@/lib/api-client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { AlertTriangle, GitCompareArrows, Package, Search } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { formatNumber } from "@/lib/format";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";
import { FactGroup, FactGroups, Section } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ListPager } from "@/components/list-pager";
import { ExportButtons } from "@/components/ExportButtons";

interface TopSoftware {
  name: string;
  count: number;
}

interface CompareResult {
  software: string;
  totalNodes: number;
  totalRows: number;
  versions: Array<{ version: string; nodes: number }>;
  results: Array<{ nodeId: string; hostname: string; name: string; version: string; publisher: string }>;
}

const PAGE = 200;

/** The compared name lives in the URL (?software=), so Back and a shared link open the same comparison */
function readSoftwareParam(): string {
  if (typeof window === "undefined") return "";
  return new URLSearchParams(window.location.search).get("software") ?? "";
}

export default function SoftwareComparePage() {
  const { t } = useI18n();
  const [topSoftware, setTopSoftware] = useState<TopSoftware[] | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [compared, setCompared] = useState("");
  const [page, setPage] = useState(0);
  const [compareResult, setCompareResult] = useState<CompareResult | null>(null);
  const [comparing, setComparing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    apiClient.get<{ topSoftware: TopSoftware[] }>(`/software/compare`, { showErrorToast: false })
      .then((json) => setTopSoftware(json?.topSoftware ?? []))
      .catch(() => setTopSoftware([]));
    const read = () => {
      const fromUrl = readSoftwareParam();
      setSearchQuery(fromUrl);
      setCompared(fromUrl);
      setPage(0);
    };
    read();
    // Back/Forward between two comparisons
    window.addEventListener("popstate", read);
    return () => window.removeEventListener("popstate", read);
  }, []);

  const runCompare = useCallback(async (name: string, pageNo: number) => {
    setComparing(true);
    setError(null);
    const res = await apiClient.request<CompareResult>(
      `/software/compare?software_name=${encodeURIComponent(name)}&limit=${PAGE}&offset=${pageNo * PAGE}`, { showErrorToast: false });
    if (res.ok && res.data) setCompareResult(res.data);
    else { setCompareResult(null); setError(t("softwareCompare.loadError")); }
    setComparing(false);
  }, [t]);

  useEffect(() => {
    if (compared) runCompare(compared, page);
  }, [compared, page, runCompare]);

  function compare(name: string) {
    const trimmed = name.trim();
    if (!trimmed) return;
    setSearchQuery(trimmed);
    setPage(0);
    setCompared(trimmed);
    const url = new URL(window.location.href);
    url.searchParams.set("software", trimmed);
    window.history.pushState(window.history.state, "", url.pathname + url.search);
  }

  const versionLabel = (v: string) => (v === "Unknown" ? t("softwareCompare.unknownVersion") : v);
  const several = (compareResult?.versions.length ?? 0) > 1;

  return (
    <div className="p-6 space-y-10">
      <PageHeader
        title={t("softwareCompare.title")}
        description={t("softwareCompare.description")}
        actions={<ExportButtons type="software" />}
      />

      <form onSubmit={(e) => { e.preventDefault(); compare(searchQuery); }} className="flex max-w-xl gap-2" role="search">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
          <input
            type="search"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder={t("softwareCompare.searchPlaceholder")}
            aria-label={t("softwareCompare.searchLabel")}
            className="h-9 w-full rounded-md border bg-background pl-8 pr-3 text-sm"
          />
        </div>
        <Button type="submit" size="sm" variant="outline" className="h-9" disabled={comparing || !searchQuery.trim()}>
          <GitCompareArrows aria-hidden="true" />{t("softwareCompare.compare")}
        </Button>
      </form>

      {compared && (
        <Section title={t("softwareCompare.resultTitle", { name: compared })} icon={Package}>
          {error ? (
            <p role="alert" className="text-sm text-red-500">{error}</p>
          ) : !compareResult ? (
            <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
          ) : compareResult.totalNodes === 0 ? (
            <p className="text-sm text-muted-foreground">{t("softwareCompare.noMatch", { name: compared })}</p>
          ) : (
            <div className="space-y-6">
              {several && (
                <p role="status" className="flex items-center gap-2 text-sm text-amber-600 dark:text-amber-500">
                  <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
                  {t("softwareCompare.severalVersions", { count: compareResult.versions.length })}
                </p>
              )}
              <FactGroups>
                <FactGroup title={t("softwareCompare.versionsGroup")} items={compareResult.versions.slice(0, 12).map(
                  (v): [string, React.ReactNode] => [versionLabel(v.version), formatNumber(v.nodes)])} />
                <FactGroup title={t("softwareCompare.fleetGroup")} items={[
                  [t("softwareCompare.nodes"), formatNumber(compareResult.totalNodes)],
                  [t("softwareCompare.versionCount"), formatNumber(compareResult.versions.length)],
                  [t("softwareCompare.moreVersions"), compareResult.versions.length > 12 ? formatNumber(compareResult.versions.length - 12) : null],
                ]} />
              </FactGroups>
              <div>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t("softwareCompare.hostname")}</TableHead>
                      <TableHead>{t("softwareCompare.application")}</TableHead>
                      <TableHead>{t("softwareCompare.version")}</TableHead>
                      <TableHead>{t("softwareCompare.publisher")}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {compareResult.results.map((r, i) => (
                      <TableRow key={`${r.nodeId}-${i}`}>
                        <TableCell><Link href={`/nodes/${r.nodeId}?tab=software`} className="text-primary hover:underline">{r.hostname}</Link></TableCell>
                        <TableCell className="max-w-md truncate" title={r.name}>{r.name}</TableCell>
                        <TableCell className="font-mono">{r.version || "-"}</TableCell>
                        <TableCell className="text-muted-foreground">{r.publisher || "-"}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                <ListPager page={page} total={compareResult.totalRows} onPage={setPage} size={PAGE} />
              </div>
            </div>
          )}
        </Section>
      )}

      <Section title={t("softwareCompare.topTitle")} icon={Package}>
        {topSoftware === null ? (
          <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
        ) : topSoftware.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("softwareCompare.noSoftware")}</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("softwareCompare.application")}</TableHead>
                <TableHead className="text-right">{t("softwareCompare.nodes")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {topSoftware.slice(0, 30).map((sw) => (
                <TableRow key={sw.name}>
                  <TableCell className="max-w-xl truncate">
                    <button type="button" className="text-primary hover:underline" title={t("softwareCompare.compareThis")} onClick={() => compare(sw.name)}>
                      {sw.name}
                    </button>
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{formatNumber(sw.count)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Section>
    </div>
  );
}
