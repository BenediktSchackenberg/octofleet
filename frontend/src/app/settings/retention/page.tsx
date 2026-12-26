"use client";
import { BackToSettings } from "@/components/ui/BackToSettings";
import { apiClient } from "@/lib/api-client";
import { useState, useEffect } from "react";
import { toast } from "sonner";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { formatDateTime, formatNumber } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { LoaderCircle, Lock, Save } from "lucide-react";
import { BusyButton } from "@/components/ui/busy-button";

interface RetentionJob {
  job_id: number;
  type: "retention" | "compression";
  last_run_status: string | null;
  last_successful_finish: string | null;
  next_start: string | null;
}

interface RetentionItem {
  category: string;
  table: string;
  keep_days: number;
  compress_after_days: number | null;
  legal_hold: boolean;
  management_enabled: boolean;
  default_keep_days: number;
  default_compress_after_days: number | null;
  applied: boolean;
  size_bytes: number | null;
  oldest: string | null;
  chunks?: number;
  compressed_chunks?: number;
  jobs: RetentionJob[];
  /** "rows": a plain table (the Windows event log), deleted in daily batches - no compression, no chunks */
  kind?: "hypertable" | "rows";
  index_ready?: boolean;
  last_purge_at?: string | null;
  last_purge_deleted?: number | null;
}

interface Draft { keep: string; compress: string; compressOn: boolean; }

type Translate = (key: string, vars?: Record<string, string | number>) => string;

const CATEGORIES = ["security_events", "file_events", "performance_metrics", "hardware_changes", "windows_event_log",
  "discovered_devices", "pxe_systems", "agent_installations", "discovery_probe_runs", "cluster_runs", "query_history"];
// as the server checks them (backend/retention.py)
const MIN_DAYS = 1;
const MAX_DAYS = 3650;

function formatSize(bytes: number | null): string {
  if (bytes === null || bytes === undefined) return "-";
  const units = ["B", "KB", "MB", "GB", "TB"]; // i18n-ignore
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit++; }
  return `${formatNumber(value, { maximumFractionDigits: unit >= 3 ? 1 : 0 })} ${units[unit]}`;
}

function draftOf(item: RetentionItem): Draft {
  return {
    keep: String(item.keep_days),
    compress: String(item.compress_after_days ?? item.default_compress_after_days ?? 7),
    compressOn: item.compress_after_days !== null,
  };
}

const wholeDays = (value: string) => (/^\d+$/.test(value.trim()) ? Number(value) : NaN);

/** What is wrong with a draft (the server's rules), or null */
function draftError(item: RetentionItem, draft: Draft, t: Translate): string | null {
  const keep = wholeDays(draft.keep);
  if (!(keep >= MIN_DAYS && keep <= MAX_DAYS)) return t("retentionPage.invalidKeep", { min: MIN_DAYS, max: formatNumber(MAX_DAYS) });
  if (item.kind !== "rows" && draft.compressOn) {
    const compress = wholeDays(draft.compress);
    if (!(compress >= MIN_DAYS)) return t("retentionPage.invalidCompress", { min: MIN_DAYS });
    if (compress >= keep) return t("retentionPage.compressBeforeKeep");
  }
  return null;
}

const NUMBER_INPUT = "h-8 w-20 rounded-md border border-input bg-background px-2 text-sm tabular-nums disabled:opacity-50";

/** Admin -> Retention: one row per data type, edited in its row (docs/UI-STYLE.md, settings tables) */
export default function RetentionPage() {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const { token, hasPermission } = useAuth();
  const canEdit = hasPermission("settings:write");
  const [items, setItems] = useState<RetentionItem[]>([]);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState<string | null>(null);

  async function load() {
    const data = await apiClient.get<{ retention: RetentionItem[] }>(`/retention`, { showErrorToast: false });
    const list = data?.retention || [];
    setItems(list);
    setDrafts(Object.fromEntries(list.map(i => [i.category, draftOf(i)])));
    setLoading(false);
  }
  useEffect(() => {
    if (!token) return;
    // loaded on the next tick: no state is set while the effect runs
    const timer = setTimeout(load, 0);
    return () => clearTimeout(timer);
  }, [token]);

  function setDraft(category: string, change: Partial<Draft>) {
    setDrafts(d => ({ ...d, [category]: { ...d[category], ...change } }));
  }

  async function save(item: RetentionItem, body: Record<string, unknown>) {
    setSaving(item.category);
    // the server's own message (a rule this page does not know) comes as a toast
    const result = await apiClient.put<RetentionItem>(`/retention/${item.category}`, body);
    if (result) toast.success(t("retentionPage.saved", { name: label(item.category) }));
    await load();
    setSaving(null);
  }

  async function saveDraft(item: RetentionItem) {
    const draft = drafts[item.category];
    if (draftError(item, draft, t)) return;
    const keep = wholeDays(draft.keep);
    const name = label(item.category);
    if (!item.management_enabled && !(await confirm({ title: t("retentionPage.activateConfirm", { name, days: keep }),
      body: t("retentionPage.activateConfirmBody"), confirmLabel: t("retentionPage.activate"), tone: "danger",
      testId: "retention-activate-confirm" }))) return;
    if (!item.legal_hold && keep < item.keep_days && !(await confirm({ title: t("retentionPage.shortenConfirm", { name, days: keep }),
      body: t("retentionPage.shortenConfirmBody"), confirmLabel: t("common.save"), tone: "danger",
      testId: "retention-shorten-confirm" }))) return;
    save(item, {
      keep_days: keep,
      management_enabled: true,
      compress_after_days: draft.compressOn && item.kind !== "rows" ? wholeDays(draft.compress) : null,
    });
  }

  async function toggleHold(item: RetentionItem) {
    if (!item.legal_hold || await confirm({ title: t("retentionPage.releaseHoldConfirm", { name: label(item.category) }),
      body: t("retentionPage.releaseHoldConfirmBody", { days: item.keep_days }), confirmLabel: t("retentionPage.releaseHold"),
      tone: "danger", testId: "retention-release-hold-confirm" })) {
      save(item, { legal_hold: !item.legal_hold });
    }
  }

  function label(category: string) {
    return CATEGORIES.includes(category) ? t(`retentionPage.categories.${category}.title`) : category;
  }

  /** The last run of the data type's jobs (deletion, compression) in one cell; the next run on hover */
  function lastRun(item: RetentionItem) {
    if (item.kind === "rows") {
      return (
        <span data-testid="retention-last-purge">
          {item.last_purge_at
            ? t("retentionPage.lastPurgeShort", { time: formatDateTime(item.last_purge_at), count: formatNumber(item.last_purge_deleted ?? 0) })
            : <span className="text-muted-foreground" title={t("retentionPage.notPurgedYet")}>{t("retentionPage.notRunYet")}</span>}
        </span>
      );
    }
    if (item.jobs.length === 0) return <span className="text-muted-foreground">-</span>;
    return item.jobs.map(job => {
      const failed = job.last_run_status !== null && !/success/i.test(job.last_run_status);
      return (
        <span key={job.job_id} className="block" title={t("retentionPage.jobLine", {
          type: t(`retentionPage.jobTypes.${job.type}`), id: job.job_id, next: formatDateTime(job.next_start),
          last: job.last_run_status ? t("retentionPage.lastRun", { status: job.last_run_status, time: formatDateTime(job.last_successful_finish) }) : t("retentionPage.notRunYet"),
        })}>
          <span className="text-muted-foreground">{t(`retentionPage.jobTypes.${job.type}`)}: </span>
          {job.last_run_status
            ? <StateText tone={failed ? "bad" : undefined}>{failed ? job.last_run_status : formatDateTime(job.last_successful_finish)}</StateText>
            : <span className="text-muted-foreground">{t("retentionPage.notRunYet")}</span>}
        </span>
      );
    });
  }

  return (
    <div className="p-6 space-y-6">
      {dialog}
      {/* title, one line, the rules as one short line (each column header explains its own on hover) */}
      <div>
        <BackToSettings />
        <h1 className="text-2xl font-semibold">{t("retentionPage.title")}</h1>
        <p className="text-sm text-muted-foreground">{t("retentionPage.subtitle")}</p>
        <p className="mt-1 text-sm text-muted-foreground">{t("retentionPage.help")}</p>
      </div>

      {loading ? (
        <p className="text-sm text-muted-foreground animate-pulse">{t("common.loading")}</p>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>{t("retentionPage.columns.type")}</TableHead>
              <TableHead title={t("retentionPage.keepHelp")}>{t("retentionPage.columns.keep")}</TableHead>
              <TableHead title={t("retentionPage.compressHelp")}>{t("retentionPage.columns.compress")}</TableHead>
              <TableHead title={t("retentionPage.legalHoldHelp")}>{t("retentionPage.legalHold")}</TableHead>
              <TableHead className="text-right">{t("retentionPage.columns.stored")}</TableHead>
              <TableHead>{t("retentionPage.columns.oldest")}</TableHead>
              <TableHead>{t("retentionPage.columns.lastRun")}</TableHead>
              <TableHead><span className="sr-only">{t("retentionPage.columns.actions")}</span></TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map(item => {
              const draft = drafts[item.category] || draftOf(item);
              const dirty = draft.keep !== String(item.keep_days)
                || draft.compressOn !== (item.compress_after_days !== null)
                || (draft.compressOn && draft.compress !== String(item.compress_after_days));
              const error = dirty || !item.management_enabled ? draftError(item, draft, t) : null;
              const busy = saving === item.category;
              const name = label(item.category);
              return (
                <TableRow key={item.category} data-testid={`retention-row-${item.category}`} className="align-top">
                  <TableCell className="min-w-[14rem] max-w-[22rem] whitespace-normal">
                    <span className="font-medium">{name}</span>
                    {CATEGORIES.includes(item.category) && (
                      <span className="block text-xs text-muted-foreground">{t(`retentionPage.categories.${item.category}.description`)}</span>
                    )}
                    {/* what needs attention, one line each */}
                    {!item.management_enabled ? (
                      <span className="mt-1 block text-xs text-amber-500">{t("retentionPage.activationRequired")}</span>
                    ) : !item.applied ? (
                      <span className="mt-1 block text-xs text-amber-500">{t("retentionPage.notApplied", { table: item.table })}</span>
                    ) : null}
                    {item.kind === "rows" && item.index_ready === false && (
                      <span className="mt-1 block text-xs text-amber-500">{t("retentionPage.indexPending")}</span>
                    )}
                    {error && <span role="alert" className="mt-1 block text-xs text-red-500">{error}</span>}
                  </TableCell>
                  <TableCell>
                    <span className="inline-flex items-center gap-1.5">
                      <input type="number" min={MIN_DAYS} max={MAX_DAYS} value={draft.keep} disabled={item.legal_hold || !canEdit}
                        onChange={e => setDraft(item.category, { keep: e.target.value })}
                        aria-label={t("retentionPage.keepFor", { name })} aria-invalid={!!error} className={NUMBER_INPUT} />
                      <span className="text-muted-foreground">{t("retentionPage.days")}</span>
                    </span>
                  </TableCell>
                  <TableCell>
                    {item.kind === "rows" ? (
                      // a plain table: deleted in daily batches, nothing to compress
                      <span className="text-muted-foreground" title={t("retentionPage.noCompression")}>{t("retentionPage.notCompressed")}</span>
                    ) : (
                      <span className="inline-flex items-center gap-1.5">
                        <input type="checkbox" checked={draft.compressOn} disabled={!canEdit}
                          onChange={e => setDraft(item.category, { compressOn: e.target.checked })}
                          aria-label={t("retentionPage.compressOn", { name })} />
                        <input type="number" min={MIN_DAYS} value={draft.compress} disabled={!draft.compressOn || !canEdit}
                          onChange={e => setDraft(item.category, { compress: e.target.value })}
                          aria-label={t("retentionPage.compressAfterFor", { name })} className={NUMBER_INPUT} />
                        <span className="text-muted-foreground">{t("retentionPage.days")}</span>
                      </span>
                    )}
                  </TableCell>
                  <TableCell>
                    <Button type="button" size="sm" variant="ghost" onClick={() => toggleHold(item)}
                      disabled={!item.management_enabled || busy || !canEdit}
                      aria-label={item.legal_hold ? t("retentionPage.legalHoldOn") : t("retentionPage.legalHoldOff")}
                      title={item.legal_hold ? t("retentionPage.holdActive") : t("retentionPage.legalHoldHelp")}
                      className={`-ml-2 ${item.legal_hold ? "text-red-500" : "text-muted-foreground"}`}>
                      <Lock aria-hidden="true" />{item.legal_hold ? t("retentionPage.holdOn") : t("retentionPage.holdOff")}
                    </Button>
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatSize(item.size_bytes)}
                    {item.kind !== "rows" && (item.chunks ?? 0) > 0 && (
                      <span className="block text-xs text-muted-foreground">
                        {t("retentionPage.chunksCompressed", { compressed: item.compressed_chunks ?? 0, chunks: item.chunks ?? 0 })}
                      </span>
                    )}
                  </TableCell>
                  <TableCell className="whitespace-nowrap">{item.oldest ? formatDateTime(item.oldest) : <span className="text-muted-foreground">-</span>}</TableCell>
                  <TableCell className="whitespace-nowrap">{item.management_enabled && item.applied ? lastRun(item) : <span className="text-muted-foreground">-</span>}</TableCell>
                  <TableCell className="text-right">
                    {canEdit && (
                      <BusyButton type="button" size="sm" variant={item.management_enabled ? "outline" : "default"} onAction={() => saveDraft(item)}
                        disabled={(item.management_enabled && !dirty) || !!error || busy}>
                        {busy ? <LoaderCircle className="animate-spin" aria-hidden="true" /> : <Save aria-hidden="true" />}
                        {busy ? t("retentionPage.saving") : item.management_enabled ? t("common.save") : t("retentionPage.activate")}
                      </BusyButton>
                    )}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      )}
    </div>
  );
}
