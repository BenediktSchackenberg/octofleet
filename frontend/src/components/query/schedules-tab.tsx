"use client";

import { Fragment, useCallback, useId, useState } from "react";
import { ChevronDown, ChevronRight, Play, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { BusyButton } from "@/components/ui/busy-button";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDateTime, formatDateTimeMinutes, formatNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { queryApi, type OutputFormat, type ScheduleEntry } from "@/lib/query-api";
import { LoadError, LoadingLine, RunState, SavedQueryPick, useMs } from "./parts";
import { useAnswer } from "./use-answer";

/** Labels: queryPage.cron.<index> in the locale files */
const CRON_PRESETS = ["0 * * * *", "0 */6 * * *", "0 0 * * *", "0 0 * * 1", "0 0 1 * *"];
const DAILY = CRON_PRESETS[2];

export function SchedulesTab() {
  const { t } = useI18n();
  const tq = (key: string, vars?: Record<string, string | number>) => t(`queryPage.${key}`, vars);
  const { confirm, dialog } = useConfirm();
  const [creating, setCreating] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const { data, error, loading, reload } = useAnswer(queryApi.schedules);
  const cronLabel = (cron: string) => (CRON_PRESETS.includes(cron) ? tq(`cron.${CRON_PRESETS.indexOf(cron)}`) : cron);
  const formatLabel = (format: OutputFormat) => (format === "email" ? tq("schedules.email") : format.toUpperCase());

  const runNow = async (s: ScheduleEntry) => {
    const { data: ran } = await queryApi.runSchedule(s.id);
    if (ran?.status === "success") toast.success(s.name, { description: tq("rowsIn", { count: formatNumber(ran.rowCount), ms: formatNumber(ran.executionMs) }) });
    else if (ran) toast.error(s.name, { description: ran.error ?? tq("executeFailed") });
    await reload();
  };
  const toggle = async (s: ScheduleEntry) => { if ((await queryApi.enableSchedule(s.id, !s.enabled)).ok) await reload(); };
  const remove = async (s: ScheduleEntry) => {
    if (!(await confirm({ title: tq("schedules.deleteTitle", { name: s.name }), body: tq("schedules.deleteText"), confirmLabel: t("common.delete"), tone: "danger" }))) return;
    if ((await queryApi.deleteSchedule(s.id)).ok) await reload();
  };

  return (
    <div className="space-y-4" data-testid="query-schedules">
      {dialog}
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-base font-semibold">{tq("schedules.title")}</h2>
        <Button onClick={() => setCreating(!creating)}><Plus aria-hidden="true" />{tq("schedules.create")}</Button>
      </div>
      {creating && <ScheduleForm cronLabel={cronLabel} formatLabel={formatLabel} onCancel={() => setCreating(false)}
        onCreated={async () => { setCreating(false); await reload(); }} />}
      {error && <LoadError error={error} onRetry={reload} />}
      {!data && loading && <LoadingLine />}
      {data?.length === 0 && !error && <p className="py-2 text-sm text-muted-foreground">{tq("schedules.empty")}</p>}
      {data && data.length > 0 && (
        <Table className="table-fixed">
          <TableHeader>
            <TableRow>
              <TableHead>{t("common.name")}</TableHead>
              <TableHead className="w-40">{tq("schedules.when")}</TableHead>
              <TableHead className="w-24">{tq("schedules.formatShort")}</TableHead>
              <TableHead className="w-40">{tq("saved.lastRun")}</TableHead>
              <TableHead className="w-28">{tq("schedules.lastState")}</TableHead>
              <TableHead className="w-24">{t("common.active")}</TableHead>
              <TableHead className="w-48" aria-label={t("common.actions")} />
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.map((s) => (
              <Fragment key={s.id}>
                <TableRow data-testid="schedule-row">
                  <TableCell className="whitespace-normal">
                    <button type="button" className="flex items-start gap-1.5 text-left hover:text-primary" aria-expanded={open === s.id}
                      title={tq("schedules.recent")} onClick={() => setOpen(open === s.id ? null : s.id)}>
                      {open === s.id ? <ChevronDown className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" /> : <ChevronRight className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />}
                      <span className="min-w-0 break-words font-medium">{s.name}</span>
                    </button>
                    <p className="break-words pl-5 text-xs text-muted-foreground">{s.saved_query_name}</p>
                  </TableCell>
                  <TableCell>
                    {cronLabel(s.cron_expression)}
                    {s.next_run_at && <p className="text-xs text-muted-foreground">{tq("next", { time: formatDateTimeMinutes(s.next_run_at) })}</p>}
                  </TableCell>
                  <TableCell>{formatLabel(s.output_format)}</TableCell>
                  <TableCell>{formatDateTimeMinutes(s.last_run_at)}</TableCell>
                  <TableCell><RunState status={s.last_status} /></TableCell>
                  <TableCell>
                    <BusyButton size="xs" variant="outline" role="switch" aria-checked={s.enabled} aria-label={tq("schedules.activeFor", { name: s.name })} onAction={() => toggle(s)}>
                      {s.enabled ? t("common.yes") : t("common.no")}
                    </BusyButton>
                  </TableCell>
                  <TableCell>
                    <div className="flex justify-end gap-1">
                      <BusyButton size="sm" variant="outline" icon={<Play aria-hidden="true" />} onAction={() => runNow(s)}>{tq("schedules.runNow")}</BusyButton>
                      <BusyButton size="icon-sm" variant="ghost" className="hover:text-red-600 dark:hover:text-red-400" aria-label={t("common.delete")} title={t("common.delete")}
                        icon={<Trash2 aria-hidden="true" />} onAction={() => remove(s)} />
                    </div>
                  </TableCell>
                </TableRow>
                {/* a new run loads the results again */}
                {open === s.id && <TableRow><TableCell colSpan={7}><ScheduleResults key={s.last_run_at ?? ""} id={s.id} /></TableCell></TableRow>}
              </Fragment>
            ))}
          </TableBody>
        </Table>
      )}
    </div>
  );
}

function ScheduleResults({ id }: { id: string }) {
  const { t } = useI18n();
  const ms = useMs();
  const { data, error, reload } = useAnswer(useCallback(() => queryApi.scheduleResults(id), [id]));
  if (error) return <LoadError error={error} onRetry={reload} />;
  if (!data) return <LoadingLine />;
  return (
    <div className="pl-5" data-testid="schedule-results">
      <h3 className="mb-1.5 text-xs font-medium text-muted-foreground">{t("queryPage.schedules.recent")}</h3>
      {data.length === 0 ? <p className="text-sm text-muted-foreground">{t("queryPage.schedules.noResults")}</p> : (
        <ul className="space-y-1">
          {data.map((r) => (
            <li key={r.id} className="flex flex-wrap items-center gap-x-6 gap-y-1">
              <span className="w-44">{formatDateTime(r.created_at)}</span>
              <span className="w-28"><RunState status={r.status} /></span>
              <span className="tabular-nums">{t("queryPage.rows", { count: formatNumber(r.row_count) })}</span>
              <span className="tabular-nums text-muted-foreground">{ms(r.runtime_ms)}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ScheduleForm({ cronLabel, formatLabel, onCreated, onCancel }: {
  cronLabel: (cron: string) => string; formatLabel: (format: OutputFormat) => string; onCreated: () => Promise<void>; onCancel: () => void;
}) {
  const { t } = useI18n();
  const tq = (key: string) => t(`queryPage.${key}`);
  const id = useId();
  const [name, setName] = useState("");
  const [query, setQuery] = useState<string | null>(null);
  const [cron, setCron] = useState(DAILY);
  const [format, setFormat] = useState<OutputFormat>("json");
  const create = async () => {
    if (!query) return;
    const made = await queryApi.createSchedule({ saved_query_id: query, name: name.trim(), cron_expression: cron, output_format: format });
    if (made.ok) await onCreated();
  };
  return (
    <div className="max-w-xl space-y-4 border-t border-foreground/25 pt-4" data-testid="schedule-form">
      <FormField label={tq("schedules.name")} htmlFor={`${id}-name`} required>
        <Input id={`${id}-name`} value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
      </FormField>
      <FormField label={tq("savedQuery")} required><SavedQueryPick value={query} onChange={setQuery} /></FormField>
      <div className="flex flex-wrap gap-4">
        <FormField label={tq("schedules.when")} htmlFor={`${id}-when`}>
          <select id={`${id}-when`} value={cron} onChange={(e) => setCron(e.target.value)} className={SELECT_FIELD}>
            {CRON_PRESETS.map((c) => <option key={c} value={c}>{cronLabel(c)}</option>)}
          </select>
        </FormField>
        <FormField label={tq("schedules.format")} htmlFor={`${id}-format`}>
          <select id={`${id}-format`} value={format} onChange={(e) => setFormat(e.target.value as OutputFormat)} className={SELECT_FIELD}>
            {(["json", "csv", "email"] as const).map((f) => <option key={f} value={f}>{formatLabel(f)}</option>)}
          </select>
        </FormField>
      </div>
      <div className="flex gap-2">
        <BusyButton disabled={!name.trim() || !query} onAction={create}>{t("common.create")}</BusyButton>
        <Button variant="outline" onClick={onCancel}>{t("common.cancel")}</Button>
      </div>
    </div>
  );
}
