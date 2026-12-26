"use client";

import { Fragment, useCallback, useState } from "react";
import { ChevronDown, ChevronRight, Save, SquarePen, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { ListPager, PAGE_SIZE } from "@/components/list-pager";
import { Button } from "@/components/ui/button";
import { BusyButton } from "@/components/ui/busy-button";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { SELECT_FIELD } from "@/components/ui/form-field";
import { SearchInput } from "@/components/ui/search-input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useUrlText } from "@/hooks/useUrlText";
import { formatDateTime, formatNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { queryApi, type HistoryEntry, type QueryDSL } from "@/lib/query-api";
import { LoadError, LoadingLine, QueryLine, RunState, useMs } from "./parts";
import { useAnswer } from "./use-answer";
import { useUrlFilters } from "./use-url-filters";

export function HistoryTab({ onOpen, onCleared }: { onOpen: (query: QueryDSL) => void; onCleared: () => void }) {
  const { t } = useI18n();
  const tq = (key: string, vars?: Record<string, string | number>) => t(`queryPage.${key}`, vars);
  const ms = useMs();
  const { confirm, prompt, dialog } = useConfirm();
  const { values, set, page, setPage } = useUrlFilters();
  const { q = "", status = "" } = values;
  const search = useUrlText(q, (text) => set({ q: text }));
  const [open, setOpen] = useState<string | null>(null);
  const { data, error, loading, reload } = useAnswer(useCallback(
    () => queryApi.history({ q, status, limit: PAGE_SIZE, offset: page * PAGE_SIZE }), [q, status, page]));

  const clear = async () => {
    if (!(await confirm({ title: tq("history.clearTitle"), body: tq("history.clearText"), confirmLabel: tq("history.clear"), tone: "danger" }))) return;
    if (!(await queryApi.clearHistory()).ok) return;
    set({ q: "", status: "" });
    onCleared();
    await reload();
  };
  const save = async (entry: HistoryEntry) => {
    const name = await prompt({ title: tq("history.saveTitle"), body: tq("history.saveText"), label: tq("queryName"), maxLength: 200, confirmLabel: t("common.save") });
    if (!name) return;
    const saved = await queryApi.save({ name, description: "", category: "", tags: [], is_public: false, query_dsl: entry.query_dsl });
    if (saved.ok) toast.success(tq("savedToast", { name }));
  };

  return (
    <div className="space-y-4" data-testid="query-history">
      {dialog}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold">{tq("history.title")}</h2>
          <p className="text-sm text-muted-foreground">{tq("history.text")}</p>
        </div>
        <BusyButton variant="outline" size="sm" disabled={!data?.total} icon={<Trash2 aria-hidden="true" />} onAction={clear}>{tq("history.clear")}</BusyButton>
      </div>
      <div className="flex flex-wrap gap-3">
        <SearchInput {...search.field} label={tq("history.search")} testId="history-search" />
        <select value={status} aria-label={t("common.status")} onChange={(e) => set({ status: e.target.value })} className={SELECT_FIELD}>
          <option value="">{tq("history.allStates")}</option>
          {(["success", "error", "timeout"] as const).map((s) => <option key={s} value={s}>{tq(`status.${s}`)}</option>)}
        </select>
      </div>
      {error && <LoadError error={error} onRetry={reload} />}
      {!data && loading && <LoadingLine />}
      {data && data.items.length === 0 && !error && (
        <p className="py-2 text-sm text-muted-foreground">{q || status || page ? tq("noMatch") : tq("history.empty")}</p>
      )}
      {data && data.items.length > 0 && (
        <Table className="table-fixed">
          <TableHeader>
            <TableRow>
              <TableHead className="w-44">{tq("history.time")}</TableHead>
              <TableHead className="w-28">{t("common.status")}</TableHead>
              <TableHead>{tq("history.query")}</TableHead>
              <TableHead className="w-20 text-right">{tq("history.rows")}</TableHead>
              <TableHead className="w-24 text-right">{tq("history.duration")}</TableHead>
              <TableHead className="w-52" aria-label={t("common.actions")} />
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.items.map((h) => (
              <Fragment key={h.id}>
                <TableRow data-testid="history-row">
                  <TableCell className="whitespace-nowrap">{formatDateTime(h.created_at)}</TableCell>
                  <TableCell><RunState status={h.status} /></TableCell>
                  <TableCell>
                    <button type="button" className="flex w-full min-w-0 items-center gap-1.5 text-left hover:text-primary" aria-expanded={open === h.id}
                      title={tq("history.sql")} onClick={() => setOpen(open === h.id ? null : h.id)}>
                      {open === h.id ? <ChevronDown className="size-3.5 shrink-0" aria-hidden="true" /> : <ChevronRight className="size-3.5 shrink-0" aria-hidden="true" />}
                      <span className="min-w-0"><QueryLine query={h.query_dsl} /></span>
                    </button>
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{h.status === "success" ? formatNumber(h.row_count) : "-"}</TableCell>
                  <TableCell className="text-right tabular-nums">{ms(h.runtime_ms)}</TableCell>
                  <TableCell>
                    <div className="flex justify-end gap-1">
                      <Button size="sm" variant="ghost" title={tq("rerunHint")} onClick={() => onOpen(h.query_dsl)}>
                        <SquarePen aria-hidden="true" />{tq("rerun")}
                      </Button>
                      <BusyButton size="sm" variant="ghost" title={tq("saveAs")} icon={<Save aria-hidden="true" />} onAction={() => save(h)}>
                        {t("common.save")}
                      </BusyButton>
                    </div>
                  </TableCell>
                </TableRow>
                {open === h.id && (
                  <TableRow>
                    <TableCell colSpan={6} className="whitespace-normal">
                      {h.error_message && <p className="mb-2 break-words text-sm text-red-600 dark:text-red-400">{h.error_message}</p>}
                      <pre className="whitespace-pre-wrap break-words rounded bg-muted p-2 font-mono text-xs">{h.sql_generated ?? "-"}</pre>
                    </TableCell>
                  </TableRow>
                )}
              </Fragment>
            ))}
          </TableBody>
        </Table>
      )}
      {data && <ListPager page={page} total={data.total} onPage={setPage} />}
    </div>
  );
}
