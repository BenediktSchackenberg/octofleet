"use client";
import { BackToSettings } from "@/components/ui/BackToSettings";

import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { ExternalLink, Pencil, Plus, RefreshCw, ShieldCheck, Trash2 } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { formatDateTime } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { PageHeader } from "@/components/ui/PageHeader";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { BusyButton } from "@/components/ui/busy-button";

type T = (key: string, vars?: Record<string, string | number>) => string;
const FIELD = "mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm";
// Windows' own values (the services inventory reports them like this) and technical examples
const START_MODES = ["Disabled", "Manual", "Auto"]; // i18n-ignore: Windows start modes
const SERVICE_STATES = ["Stopped", "Running"]; // i18n-ignore: Windows service states
const EXAMPLE = { // i18n-ignore: technical examples
  cves: "CVE-2026-145693, CVE-2026-42897", service: "Spooler", serverVariable: "RESPONSE_Content_Security_Policy", // i18n-ignore
  actionType: "Rewrite", condition: "{RESPONSE_CONTENT_TYPE} ^text/html", emId: "M2", // i18n-ignore
};

interface Condition { input: string; pattern: string; negate?: boolean }
interface Check {
  kind: "exchange_em" | "iis_rewrite_rule" | "service";
  id?: string;
  path?: string; direction?: "inbound" | "outbound"; fields?: Record<string, string>; conditions?: Condition[];
  name?: string; startMode?: string; state?: string;
}
interface Definition {
  id: number; key: string; source: "microsoft_em" | "custom"; title: string; cves: string[]; check: Check;
  note: string | null; source_url: string | null; versions: string | null; enabled: boolean;
  created_by: string | null; updated_at: string | null; nodes: number;
}
interface MitigationList {
  definitions: Definition[];
  microsoft_em: { checked_at: string | null; ok: boolean | null; error: string | null; definitions: number | null; sync_enabled: boolean };
}

/** One line for the check: what a node must show */
function describeCheck(c: Check, m: T): string {
  if (c.kind === "exchange_em") return m("check.exchangeEm", { id: c.id ?? "" });
  if (c.kind === "service") return m("check.service", { name: c.name ?? "", state: [c.startMode, c.state].filter(Boolean).join(", ") });
  const fields = Object.entries(c.fields ?? {}).map(([k, v]) => `${k}=${v}`).join(", ");
  return m("check.rewrite", { direction: c.direction ?? "outbound", path: c.path ?? "/", fields: fields || "-" });
}

/** Vulnerabilities: Microsoft's Exchange emergency mitigations (synced) and the checks admins define. */
export default function MitigationsPage() {
  const { t } = useI18n();
  const m: T = (key, vars) => t(`mitigationsPage.${key}`, vars);
  const { confirm, dialog } = useConfirm();
  const { hasPermission } = useAuth();
  const canRead = hasPermission("vulnerabilities:read");
  const canWrite = hasPermission("settings:write");
  const [data, setData] = useState<MitigationList | null>(null);
  const [editing, setEditing] = useState<Definition | "new" | null>(null);
  const [syncing, setSyncing] = useState(false);

  const [version, setVersion] = useState(0);
  const load = useCallback(() => setVersion((v) => v + 1), []);
  useEffect(() => {
    if (!canRead) return;
    apiClient.get<MitigationList>("/vulnerabilities/mitigations", { showErrorToast: false })
      .then((result) => (result ? setData(result) : toast.error(m("loadError"))));
  }, [canRead, version]); // eslint-disable-line react-hooks/exhaustive-deps -- m only wraps t

  async function toggle(d: Definition) {
    const ok = await apiClient.put(`/vulnerabilities/mitigations/${d.id}`, { enabled: !d.enabled }, { showErrorToast: false });
    if (!ok) toast.error(m("saveError"));
    load();
  }
  async function remove(d: Definition) {
    if (!(await confirm({ title: m("confirmDelete", { name: d.title }), body: m("confirmDeleteBody"),
      confirmLabel: t("common.delete"), tone: "danger", testId: "mitigation-delete-confirm" }))) return;
    const ok = await apiClient.delete(`/vulnerabilities/mitigations/${d.id}`, { showErrorToast: false });
    if (!ok) toast.error(m("saveError"));
    load();
  }
  async function sync() {
    setSyncing(true);
    try {
      const result = await apiClient.post<{ definitions: number }>("/vulnerabilities/mitigations/microsoft/sync", {}, { showErrorToast: false });
      if (result) toast.success(m("synced", { count: result.definitions }));
      else toast.error(m("syncError"));
    } finally { setSyncing(false); load(); }
  }

  if (!canRead) return <p className="p-6 text-sm text-muted-foreground">{m("noPermission")}</p>;
  const em = data?.microsoft_em;
  return (
    <div className="p-6 space-y-6">
      {dialog}
      <div>
        <BackToSettings />
        <PageHeader title={m("title")} description={m("description")}
          actions={canWrite && <div className="flex gap-2">
            <BusyButton size="sm" variant="outline" onAction={sync} disabled={syncing}><RefreshCw aria-hidden="true" className={syncing ? "animate-spin" : ""} />{m("syncNow")}</BusyButton>
            <Button size="sm" variant="outline" onClick={() => setEditing("new")}><Plus aria-hidden="true" />{m("new")}</Button>
          </div>} />
      </div>
      <p className="flex items-start gap-2 text-sm text-muted-foreground"><ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />{m("hint")}</p>
      {em && (
        <p className="text-sm text-muted-foreground" data-testid="em-sync-state">
          {/* the last read or import first; without the daily sync, an import is the only way the table changes */}
          {!em.checked_at ? (em.sync_enabled ? m("syncNever") : m("syncOff"))
            : em.ok ? m("syncOk", { time: formatDateTime(em.checked_at), count: em.definitions ?? 0 })
            : <span className="text-amber-600 dark:text-amber-500">{m("syncFailed", { time: formatDateTime(em.checked_at), error: em.error ?? "" })}</span>}
          {em.checked_at && !em.sync_enabled && <> {m("syncOffShort")}</>}
        </p>
      )}
      {!data ? <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
        : data.definitions.length === 0 ? <p className="text-sm text-muted-foreground">{m("empty")}</p>
        : (
          <Table>
            <TableHeader><TableRow>
              <TableHead>{m("mitigation")}</TableHead><TableHead>{m("cves")}</TableHead><TableHead>{m("checkColumn")}</TableHead>
              <TableHead>{m("nodes")}</TableHead><TableHead>{m("state")}</TableHead>
              <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {data.definitions.map((d) => (
                <TableRow key={d.id} className="align-top">
                  <TableCell className="whitespace-normal">
                    <div className="font-medium">{d.title}</div>
                    <div className="text-xs text-muted-foreground">
                      {d.source === "microsoft_em" ? m("fromMicrosoft") : m("fromAdmin", { name: d.created_by ?? "-" })}
                      {d.versions && <> · {d.versions}</>}
                      {d.source_url && <> · <a href={d.source_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-0.5 text-primary hover:underline">{m("source")}<ExternalLink className="h-3 w-3" aria-hidden="true" /></a></>}
                    </div>
                    {d.note && <div className="text-xs text-muted-foreground">{d.note}</div>}
                  </TableCell>
                  <TableCell className="whitespace-normal font-mono text-xs">{d.cves.join(", ")}</TableCell>
                  <TableCell className="whitespace-normal text-xs">{describeCheck(d.check, m)}</TableCell>
                  <TableCell className="tabular-nums">{d.nodes}</TableCell>
                  <TableCell>{d.enabled
                    ? <span className="text-green-600 dark:text-green-500">{m("active")}</span>
                    : <span className="text-muted-foreground">{m("inactive")}</span>}</TableCell>
                  <TableCell className="text-right">
                    {canWrite && <div className="flex justify-end gap-2">
                      <Button size="sm" variant="outline" onClick={() => toggle(d)}>{d.enabled ? m("deactivate") : m("activate")}</Button>
                      {d.source === "custom" && <>
                        <Button size="sm" variant="ghost" onClick={() => setEditing(d)} aria-label={m("editNamed", { name: d.title })}><Pencil aria-hidden="true" /></Button>
                        <BusyButton size="sm" variant="ghost" className="text-red-600 dark:text-red-500" onAction={() => remove(d)} aria-label={m("deleteNamed", { name: d.title })}><Trash2 aria-hidden="true" /></BusyButton>
                      </>}
                    </div>}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      {editing && <DefinitionDialog definition={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={load} t={t} />}
    </div>
  );
}

/** "input pattern" per line, "!" before the input negates */
function conditionsToText(conditions: Condition[] | undefined): string {
  return (conditions ?? []).map((c) => `${c.negate ? "!" : ""}${c.input} ${c.pattern}`).join("\n");
}
function textToConditions(text: string): Condition[] {
  return text.split("\n").map((line) => line.trim()).filter(Boolean).map((line) => {
    const negate = line.startsWith("!");
    const rest = negate ? line.slice(1) : line;
    const space = rest.indexOf(" ");
    return space < 0 ? { input: rest, pattern: "" } : { input: rest.slice(0, space), pattern: rest.slice(space + 1).trim(), negate };
  });
}

function DefinitionDialog({ definition, onClose, onSaved, t }: { definition: Definition | null; onClose: () => void; onSaved: () => void; t: T }) {
  const m: T = (key, vars) => t(`mitigationsPage.${key}`, vars);
  const c = definition?.check;
  const [title, setTitle] = useState(definition?.title ?? "");
  const [cves, setCves] = useState(definition?.cves.join(", ") ?? "");
  const [note, setNote] = useState(definition?.note ?? "");
  const [kind, setKind] = useState<Check["kind"]>(c?.kind ?? "iis_rewrite_rule");
  const [emId, setEmId] = useState(c?.id ?? "");
  const [service, setService] = useState(c?.name ?? "");
  const [startMode, setStartMode] = useState(c?.startMode ?? "Disabled");
  const [state, setState] = useState(c?.state ?? "");
  const [path, setPath] = useState(c?.path ?? "/owa");
  const [direction, setDirection] = useState<"inbound" | "outbound">(c?.direction ?? "outbound");
  const [serverVariable, setServerVariable] = useState(c?.fields?.serverVariable ?? "");
  const [actionType, setActionType] = useState(c?.fields?.actionType ?? "");
  const [actionValue, setActionValue] = useState(c?.fields?.actionValue ?? "");
  const [conditions, setConditions] = useState(conditionsToText(c?.conditions));
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  function check(): Check {
    if (kind === "exchange_em") return { kind, id: emId.trim() };
    if (kind === "service") return { kind, name: service.trim(), ...(startMode ? { startMode } : {}), ...(state ? { state } : {}) };
    const fields = Object.fromEntries(Object.entries({ serverVariable, actionType, actionValue }).filter(([, v]) => v.trim() !== ""));
    return { kind, path: path.trim(), direction, fields, conditions: textToConditions(conditions) };
  }
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError("");
    const body = { title, cves: cves.split(/[\s,;]+/).filter(Boolean), note, check: check() };
    let ok: boolean;
    if (definition) ok = !!(await apiClient.put(`/vulnerabilities/mitigations/${definition.id}`, body, { showErrorToast: false }));
    else {
      const res = await apiClient.richPost(`/vulnerabilities/mitigations`, body, { showErrorToast: false });
      ok = res.ok;
      if (!ok) setError(res.error || m("saveError"));
    }
    setSaving(false);
    if (!ok) { if (definition) setError(m("saveError")); return; }
    onSaved();
    onClose();
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-h-[90vh] max-w-2xl overflow-y-auto">
        <DialogHeader><DialogTitle>{definition ? m("edit") : m("new")}</DialogTitle></DialogHeader>
        <form onSubmit={submit} className="space-y-4 text-sm">
          <label className="block">{m("titleLabel")}<input type="text" value={title} onChange={(e) => setTitle(e.target.value)} className={FIELD} required /></label>
          <label className="block">{m("cvesLabel")}<input type="text" value={cves} onChange={(e) => setCves(e.target.value)} placeholder={EXAMPLE.cves} className={`${FIELD} font-mono`} required /></label>
          <label className="block">{m("kind")}
            <select value={kind} onChange={(e) => setKind(e.target.value as Check["kind"])} className={FIELD}>
              <option value="iis_rewrite_rule">{m("kinds.iis_rewrite_rule")}</option>
              <option value="service">{m("kinds.service")}</option>
              <option value="exchange_em">{m("kinds.exchange_em")}</option>
            </select>
          </label>
          {kind === "exchange_em" && (
            <label className="block">{m("emId")}<input type="text" value={emId} onChange={(e) => setEmId(e.target.value)} placeholder={EXAMPLE.emId} className={FIELD} required /></label>
          )}
          {kind === "service" && (
            <div className="grid grid-cols-3 gap-4">
              <label className="block">{m("serviceName")}<input type="text" value={service} onChange={(e) => setService(e.target.value)} placeholder={EXAMPLE.service} className={FIELD} required /></label>
              <label className="block">{m("startMode")}
                <select value={startMode} onChange={(e) => setStartMode(e.target.value)} className={FIELD}>
                  <option value="">{m("any")}</option>{START_MODES.map((v) => <option key={v} value={v}>{v}</option>)}
                </select></label>
              <label className="block">{m("serviceState")}
                <select value={state} onChange={(e) => setState(e.target.value)} className={FIELD}>
                  <option value="">{m("any")}</option>{SERVICE_STATES.map((v) => <option key={v} value={v}>{v}</option>)}
                </select></label>
            </div>
          )}
          {kind === "iis_rewrite_rule" && <>
            <p className="text-muted-foreground">{m("rewriteHint")}</p>
            <div className="grid grid-cols-2 gap-4">
              <label className="block">{m("appPath")}<input type="text" value={path} onChange={(e) => setPath(e.target.value)} className={`${FIELD} font-mono`} required /></label>
              <label className="block">{m("direction")}
                <select value={direction} onChange={(e) => setDirection(e.target.value as "inbound" | "outbound")} className={FIELD}>
                  <option value="outbound">{m("outbound")}</option><option value="inbound">{m("inbound")}</option>
                </select></label>
              <label className="block">{m("serverVariable")}<input type="text" value={serverVariable} onChange={(e) => setServerVariable(e.target.value)} placeholder={EXAMPLE.serverVariable} className={`${FIELD} font-mono`} /></label>
              <label className="block">{m("actionType")}<input type="text" value={actionType} onChange={(e) => setActionType(e.target.value)} placeholder={EXAMPLE.actionType} className={`${FIELD} font-mono`} /></label>
            </div>
            <label className="block">{m("actionValue")}<input type="text" value={actionValue} onChange={(e) => setActionValue(e.target.value)} className={`${FIELD} font-mono`} /></label>
            <label className="block">{m("conditions")}
              <textarea value={conditions} onChange={(e) => setConditions(e.target.value)} rows={3} placeholder={EXAMPLE.condition} className={`${FIELD} font-mono`} />
              <span className="text-xs text-muted-foreground">{m("conditionsHint")}</span></label>
          </>}
          <label className="block">{m("note")}<input type="text" value={note} onChange={(e) => setNote(e.target.value)} className={FIELD} /></label>
          {error && <p role="alert" className="text-red-500">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>{t("common.cancel")}</Button>
            <Button type="submit" disabled={saving || !title || !cves}>{definition ? t("common.save") : t("common.create")}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
