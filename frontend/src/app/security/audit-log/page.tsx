"use client";
import { apiClient } from "@/lib/api-client";
import { useState, useEffect } from "react";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { PageHeader } from "@/components/ui/PageHeader";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ListPager } from "@/components/list-pager";

interface AuditEvent { id: string; ts: string; actor_user_id: string; action: string; object_type: string; object_id: string; details: Record<string, unknown>; }

const PAGE = 100;

export default function AuditLogPage() {
  const { t } = useI18n();
  const [events, setEvents] = useState<AuditEvent[] | null>(null);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const [error, setError] = useState(false);
  const { token } = useAuth();

  useEffect(() => {
    if (!token) return;
    apiClient.get<{ events: AuditEvent[]; total?: number }>(`/audit/ui-events?limit=${PAGE}&offset=${page * PAGE}`, { showErrorToast: false })
      .then((d) => { if (!d) { setError(true); return; } setEvents(d.events || []); setTotal(d.total ?? d.events?.length ?? 0); })
      .catch(() => setError(true));
  }, [token, page]);

  return (
    <div className="p-6 space-y-6">
      <PageHeader title={t("accessAudit.title")} description={t("accessAudit.description")} />
      {error ? (
        <p role="alert" className="text-sm text-red-500">{t("accessAudit.loadError")}</p>
      ) : events === null ? (
        <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
      ) : events.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t("accessAudit.empty")}</p>
      ) : (
        <>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("accessAudit.time")}</TableHead>
                <TableHead>{t("accessAudit.actor")}</TableHead>
                <TableHead>{t("accessAudit.action")}</TableHead>
                <TableHead>{t("accessAudit.object")}</TableHead>
                <TableHead>{t("accessAudit.details")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {events.map((e) => (
                <TableRow key={e.id}>
                  <TableCell>{formatDateTime(e.ts)}</TableCell>
                  <TableCell className="font-medium">{e.actor_user_id}</TableCell>
                  <TableCell className="font-mono">{e.action}</TableCell>
                  <TableCell title={e.object_id}>{e.object_type} <span className="text-muted-foreground">{e.object_id?.substring(0, 8)}</span></TableCell>
                  <TableCell className="max-w-md truncate font-mono text-xs text-muted-foreground" title={JSON.stringify(e.details)}>{JSON.stringify(e.details)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <ListPager page={page} total={total} onPage={setPage} size={PAGE} />
        </>
      )}
    </div>
  );
}
