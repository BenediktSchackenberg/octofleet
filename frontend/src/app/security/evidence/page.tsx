"use client";
import { apiClient } from "@/lib/api-client";
import { useState, useEffect } from "react";
import { useAuth } from "@/lib/auth-context";
import { Plus } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { PageHeader } from "@/components/ui/PageHeader";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { BusyButton } from "@/components/ui/busy-button";

interface Export { id: string; scope: string; filter_criteria: Record<string, unknown>; manifest_hash: string; created_by: string; created_at: string; }

export default function EvidencePage() {
  const { t } = useI18n();
  const [exports, setExports] = useState<Export[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { token } = useAuth();

  async function fetchExports() {
    const data = await apiClient.get<{ exports: Export[] }>(`/evidence/exports`, { showErrorToast: false });
    setExports(data?.exports || []);
  }
  useEffect(() => { if (token) fetchExports(); }, [token]);

  async function createExport() {
    // the server records the logged-in user as the creator
    const res = await apiClient.richPost(`/evidence/export`, { scope: "manual", filter: { type: "full_export", timestamp: new Date().toISOString() } }, { showErrorToast: false });
    setError(res.ok ? null : res.error || t("evidencePage.createError"));
    fetchExports();
  }

  return (
    <div className="p-6 space-y-6">
      <PageHeader
        title={t("evidencePage.title")}
        description={t("evidencePage.description")}
        actions={<BusyButton size="sm" variant="outline" onAction={createExport}><Plus aria-hidden="true" />{t("evidencePage.newExport")}</BusyButton>}
      />
      {error && <p role="alert" className="text-sm text-red-500">{error}</p>}
      {exports === null ? (
        <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
      ) : exports.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t("evidencePage.empty")}</p>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>{t("evidencePage.created")}</TableHead>
              <TableHead>{t("evidencePage.scope")}</TableHead>
              <TableHead>{t("evidencePage.createdBy")}</TableHead>
              <TableHead>{t("evidencePage.manifest")}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {exports.map((e) => (
              <TableRow key={e.id}>
                <TableCell>{formatDateTime(e.created_at)}</TableCell>
                <TableCell>{e.scope}</TableCell>
                <TableCell>{e.created_by || "-"}</TableCell>
                <TableCell className="font-mono text-xs text-muted-foreground" title={e.manifest_hash ?? undefined}>{e.manifest_hash ? `${e.manifest_hash.substring(0, 16)}…` : "-"}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </div>
  );
}
