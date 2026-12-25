"use client";

import { useCallback, useState } from "react";
import { Copy, Pencil, Play, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { ListPager, PAGE_SIZE } from "@/components/list-pager";
import { Button } from "@/components/ui/button";
import { BusyButton } from "@/components/ui/busy-button";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { SELECT_FIELD } from "@/components/ui/form-field";
import { SearchInput } from "@/components/ui/search-input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useUrlText } from "@/hooks/useUrlText";
import { formatDateTimeMinutes, formatNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { queryApi, type QueryResult, type SavedFields, type SavedQuery } from "@/lib/query-api";
import { LoadError, LoadingLine, ResultTable, useMs } from "./parts";
import { SavedQueryForm } from "./saved-query-form";
import { useAnswer } from "./use-answer";
import { useUrlFilters } from "./use-url-filters";

export function SavedTab({ onOpen, onSaveCurrent, onRan }: { onOpen: (saved: SavedQuery) => void; onSaveCurrent: () => void; onRan: () => void }) {
  const { t } = useI18n();
  const tq = (key: string, vars?: Record<string, string | number>) => t(`queryPage.${key}`, vars);
  const ms = useMs();
  const { confirm, dialog } = useConfirm();
  const { values, set, page, setPage } = useUrlFilters();
  const { q = "", category = "", tag = "" } = values;
  const search = useUrlText(q, (text) => set({ q: text }));
  const [editing, setEditing] = useState<SavedQuery | null>(null);
  const [ran, setRan] = useState<{ name: string; result: QueryResult } | null>(null);
  const { data, error, loading, reload } = useAnswer(useCallback(
    () => queryApi.saved({ q, category, tag, limit: PAGE_SIZE, offset: page * PAGE_SIZE }), [q, category, tag, page]));

  const run = async (saved: SavedQuery) => {
    const answer = await queryApi.runSaved(saved.id);
    if (answer.data) setRan({ name: saved.name, result: answer.data });
    onRan();
    await reload();
  };
  const update = async (saved: SavedQuery, fields: Omit<SavedFields, "query_dsl">) => {
    if (!(await queryApi.updateSaved(saved.id, fields)).ok) return;
    setEditing(null);
    toast.success(tq("savedToast", { name: fields.name }));
    await reload();
  };
  const duplicate = async (saved: SavedQuery) => {
    const answer = await queryApi.duplicateSaved(saved.id);
    if (!answer.data) return;
    toast.success(tq("savedToast", { name: answer.data.name }));
    await reload();
  };
  const remove = async (saved: SavedQuery) => {
    if (!(await confirm({ title: tq("saved.deleteTitle", { name: saved.name }), body: tq("saved.deleteText"), confirmLabel: t("common.delete"), tone: "danger" }))) return;
    if (!(await queryApi.deleteSaved(saved.id)).ok) return;
    // the last entry of a page: back to the page before
    if (page > 0 && data?.items.length === 1) setPage(page - 1);
    else await reload();
  };
  const filter = (label: string, all: string, value: string, options: string[], key: "category" | "tag") => (
    <select value={value} aria-label={label} onChange={(e) => set({ [key]: e.target.value })} className={`${SELECT_FIELD} max-w-56`}>
      <option value="">{all}</option>
      {(value && !options.includes(value) ? [value, ...options] : options).map((o) => <option key={o} value={o}>{o}</option>)}
    </select>
  );

  return (
    <div className="space-y-4" data-testid="query-saved">
      {dialog}
      <div className="flex flex-wrap items-center gap-3">
        <SearchInput {...search.field} label={tq("saved.search")} testId="saved-search" />
        {filter(tq("category"), tq("saved.allCategories"), category, data?.categories ?? [], "category")}
        {filter(tq("saved.tag"), tq("saved.allTags"), tag, data?.tags ?? [], "tag")}
        <Button className="ml-auto" onClick={onSaveCurrent}><Plus aria-hidden="true" />{tq("saveCurrent")}</Button>
      </div>
      {error && <LoadError error={error} onRetry={reload} />}
      {!data && loading && <LoadingLine />}
      {data && data.items.length === 0 && !error && (
        <p className="py-2 text-sm text-muted-foreground">{q || category || tag || page ? tq("noMatch") : tq("saved.empty")}</p>
      )}
      {data && data.items.length > 0 && (
        <Table className="table-fixed">
          <TableHeader>
            <TableRow>
              <TableHead>{t("common.name")}</TableHead>
              <TableHead className="w-32">{tq("category")}</TableHead>
              <TableHead className="w-36">{tq("saved.owner")}</TableHead>
              <TableHead className="w-20 text-right">{tq("saved.runs")}</TableHead>
              <TableHead className="w-24 text-right" title={tq("saved.averageHint")}>{tq("saved.average")}</TableHead>
              <TableHead className="w-40">{tq("saved.lastRun")}</TableHead>
              <TableHead className="w-56" aria-label={t("common.actions")} />
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.items.map((s) => (
              <TableRow key={s.id} data-testid="saved-row">
                <TableCell className="whitespace-normal align-top">
                  <button type="button" className="break-words text-left font-medium hover:text-primary hover:underline" title={tq("rerunHint")} onClick={() => onOpen(s)}>{s.name}</button>
                  {s.description && <p className="break-words text-xs text-muted-foreground">{s.description}</p>}
                  {s.tags.length > 0 && (
                    <div className="mt-0.5 flex flex-wrap gap-x-2 text-xs text-muted-foreground">
                      {s.tags.map((name) => <button key={name} type="button" className="hover:text-foreground hover:underline" onClick={() => set({ tag: name })}>#{name}</button>)}
                    </div>
                  )}
                </TableCell>
                <TableCell className="truncate align-top" title={s.category ?? undefined}>{s.category || "-"}</TableCell>
                <TableCell className="align-top">
                  <span className="block truncate" title={s.created_by}>{s.created_by}</span>
                  <span className="text-xs text-muted-foreground">{s.is_public ? tq("public") : tq("private")}</span>
                </TableCell>
                <TableCell className="text-right align-top tabular-nums">{formatNumber(s.run_count)}</TableCell>
                <TableCell className="text-right align-top tabular-nums">{ms(s.avg_runtime_ms)}</TableCell>
                <TableCell className="align-top">{formatDateTimeMinutes(s.last_run_at)}</TableCell>
                <TableCell className="align-top">
                  <div className="flex justify-end gap-1">
                    <BusyButton size="sm" variant="outline" icon={<Play aria-hidden="true" />} onAction={() => run(s)}>{tq("run")}</BusyButton>
                    <Button size="icon-sm" variant="ghost" aria-label={t("common.edit")} title={t("common.edit")} onClick={() => setEditing(s)}><Pencil aria-hidden="true" /></Button>
                    <BusyButton size="icon-sm" variant="ghost" aria-label={tq("duplicate")} title={tq("duplicate")} icon={<Copy aria-hidden="true" />} onAction={() => duplicate(s)} />
                    <BusyButton size="icon-sm" variant="ghost" className="hover:text-red-600 dark:hover:text-red-400" aria-label={t("common.delete")} title={t("common.delete")}
                      icon={<Trash2 aria-hidden="true" />} onAction={() => remove(s)} />
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {data && <ListPager page={page} total={data.total} onPage={setPage} />}
      {editing && (
        <Dialog open onOpenChange={(isOpen) => { if (!isOpen) setEditing(null); }}>
          <DialogContent className="max-w-xl">
            <DialogHeader>
              <DialogTitle>{tq("saved.edit")}</DialogTitle>
              <DialogDescription>{tq("saved.editText")}</DialogDescription>
            </DialogHeader>
            <SavedQueryForm saved={editing} onSave={(fields) => update(editing, fields)} onCancel={() => setEditing(null)} />
          </DialogContent>
        </Dialog>
      )}
      {ran && (
        <Dialog open onOpenChange={(isOpen) => { if (!isOpen) setRan(null); }}>
          <DialogContent className="max-w-5xl" data-testid="saved-result">
            <DialogHeader>
              <DialogTitle className="break-words pr-6">{ran.name}</DialogTitle>
              <DialogDescription>{tq("rowsIn", { count: formatNumber(ran.result.rowCount), ms: formatNumber(ran.result.executionMs) })}</DialogDescription>
            </DialogHeader>
            {ran.result.rows.length > 0 && <ResultTable result={ran.result} className="max-h-[60vh]" />}
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}
