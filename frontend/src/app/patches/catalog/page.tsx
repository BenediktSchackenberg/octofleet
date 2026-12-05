'use client';
/* eslint-disable react/jsx-key -- fact rows are [label, value] tuples, each value rendered once */
import { apiClient } from "@/lib/api-client";

import { useState, useEffect } from 'react';
import { useSearchParams } from 'next/navigation';
import Link from 'next/link';
import { ArrowLeft, Shield, Server, CheckCircle, XCircle, Clock } from 'lucide-react';
import { formatLocalDate } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { isKblessKey } from "@/lib/update-tables";
import { PageHeader } from "@/components/ui/PageHeader";
import { FactGroup, FactGroups, Section } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

interface PatchDetail {
  id: string; kb_id: string; title: string; description: string;
  severity: string | null; category: string; is_approved: boolean; is_excluded: boolean;
  os_targets: string[]; release_date: string; supersedes: string[];
  approved_by: string; approved_at: string; created_at: string;
  affected_nodes: Array<{
    node_id: string; hostname: string; status: string; detected_at: string; installed_at: string; error_message: string;
  }>;
}

export default function PatchCatalogPage() {
  const searchParams = useSearchParams();
  const { t } = useI18n();
  const c = (key: string, vars?: Record<string, string | number>) => t(`patchCatalog.${key}`, vars);
  const patchId = searchParams.get('id');
  const [patch, setPatch] = useState<PatchDetail|null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!patchId) { setLoading(false); return; }
    apiClient.get<PatchDetail>(`/patches/catalog/${patchId}`, { showErrorToast: false })
      .then(d => { setPatch(d); setLoading(false); })
      .catch(() => setLoading(false));
  }, [patchId]);

  if (!patchId) return (
    <div className="p-6"><p className="text-sm text-muted-foreground">{c("pick")} <Link href="/patches" className="text-primary hover:underline">{c("toPatches")}</Link></p></div>
  );
  if (loading) return <div className="p-6 text-sm text-muted-foreground">{t("common.loading")}</div>;
  if (!patch) return <div className="p-6 text-sm text-muted-foreground">{c("notFound")}</div>;

  const STATUS: Record<string, string> = {
    installed: "text-green-600 dark:text-green-500", failed: "text-red-600 dark:text-red-500", excluded: "text-muted-foreground",
  };
  const statusIcon = (s: string) => {
    switch (s) {
      case 'installed': return <CheckCircle className="h-4 w-4" aria-hidden="true" />;
      case 'failed': case 'excluded': return <XCircle className="h-4 w-4" aria-hidden="true" />;
      default: return <Clock className="h-4 w-4" aria-hidden="true" />;
    }
  };
  const state = patch.is_excluded ? "excluded" : patch.is_approved ? "approved" : "pending";

  return (
    <div className="p-6 space-y-10">
      <div className="space-y-2">
        <Link href="/patches" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="h-4 w-4" aria-hidden="true" />{c("back")}</Link>
        <PageHeader title={patch.title} description={patch.kb_id && !isKblessKey(patch.kb_id) ? patch.kb_id : undefined} />
      </div>
      <Section title={c("detailsTitle")} icon={Shield}>
        <FactGroups>
          <FactGroup title={c("patchGroup")} items={[
            [c("state"), <span className={state === "excluded" ? "text-red-600 dark:text-red-500" : state === "approved" ? "text-green-600 dark:text-green-500" : "text-amber-600 dark:text-amber-500"}>{c(`states.${state}`)}</span>],
            [c("severity"), <span className={patch.severity === "critical" ? "text-red-600 dark:text-red-500" : ""}>{patch.severity || "-"}</span>],
            [c("category"), patch.category],
            [c("released"), patch.release_date ? formatLocalDate(patch.release_date) : null],
            [c("approvedBy"), patch.approved_by || null],
          ]} />
          {patch.description ? <p className="text-sm text-muted-foreground">{patch.description}</p> : <div />}
        </FactGroups>
      </Section>
      <Section title={c("nodesTitle", { count: patch.affected_nodes.length })} icon={Server}>
        {patch.affected_nodes.length === 0 ? <p className="text-sm text-muted-foreground">{c("noNodes")}</p> : (
          <Table>
            <TableHeader><TableRow>
              <TableHead>{c("node")}</TableHead><TableHead>{c("state")}</TableHead><TableHead>{c("detected")}</TableHead>
              <TableHead>{c("installed")}</TableHead><TableHead>{c("error")}</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {patch.affected_nodes.map(n => (
                <TableRow key={n.node_id}>
                  <TableCell><Link href={`/nodes/${n.node_id}?tab=updates`} className="text-primary hover:underline">{n.hostname || n.node_id}</Link></TableCell>
                  <TableCell><span className={`inline-flex items-center gap-1 ${STATUS[n.status] ?? "text-amber-600 dark:text-amber-500"}`}>{statusIcon(n.status)}{n.status}</span></TableCell>
                  <TableCell>{n.detected_at ? formatLocalDate(n.detected_at) : '-'}</TableCell>
                  <TableCell>{n.installed_at ? formatLocalDate(n.installed_at) : '-'}</TableCell>
                  <TableCell className="whitespace-normal text-red-600 dark:text-red-500">{n.error_message || ''}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Section>
    </div>
  );
}
