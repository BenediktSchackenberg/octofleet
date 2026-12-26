"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";
import { BarChart3, Hash, List, Pencil, PieChart, Plus, Table2, Trash2, TrendingUp, type LucideIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { BusyButton, RefreshButton } from "@/components/ui/busy-button";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { formatNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { queryApi, type Dashboard, type DashboardWidget, type QueryResult, type Visualization } from "@/lib/query-api";
import { cellText, LoadError, LoadingLine, ResultTable, SavedQueryPick } from "./parts";
import { useAnswer } from "./use-answer";
import { useUrlFilters } from "./use-url-filters";

const VISUALIZATIONS: Record<Visualization, LucideIcon> = {
  table: Table2, number: Hash, bar: BarChart3, list: List, pie: PieChart, line: TrendingUp,
};
const NOT_YET: Visualization[] = ["pie", "line"];

export function DashboardsTab() {
  const { t } = useI18n();
  const tq = (key: string) => t(`queryPage.${key}`);
  const { values, set } = useUrlFilters();
  const chosen = values.dashboard ?? "";
  const [creating, setCreating] = useState(false);
  const { data, error, loading, reload } = useAnswer(queryApi.dashboards);
  return (
    <div className="space-y-4" data-testid="query-dashboards">
      <div className="flex flex-wrap items-center gap-3">
        <select value={chosen} aria-label={tq("dash.choose")} onChange={(e) => set({ dashboard: e.target.value })} className={`${SELECT_FIELD} w-80 max-w-full`}>
          <option value="">{tq("dash.choose")}</option>
          {data?.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </select>
        <Button className="ml-auto" onClick={() => setCreating(!creating)}><Plus aria-hidden="true" />{tq("dash.new")}</Button>
      </div>
      {creating && (
        <div className="border-t border-foreground/25 pt-4">
          <DashboardForm onCancel={() => setCreating(false)} onSave={async (fields) => {
            const made = await queryApi.createDashboard(fields);
            if (!made.data) return;
            setCreating(false);
            await reload();
            set({ dashboard: made.data.id });
          }} />
        </div>
      )}
      {error && <LoadError error={error} onRetry={reload} />}
      {!data && loading && <LoadingLine />}
      {chosen ? <DashboardView key={chosen} id={chosen} onRenamed={reload} onDeleted={async () => { set({ dashboard: "" }); await reload(); }} />
        : data && !creating && <p className="py-2 text-sm text-muted-foreground">{data.length ? tq("dash.pick") : tq("dash.none")}</p>}
    </div>
  );
}

function DashboardForm({ dashboard, onSave, onCancel }: {
  dashboard?: Dashboard; onSave: (fields: { name: string; description: string }) => Promise<void>; onCancel: () => void;
}) {
  const { t } = useI18n();
  const id = useId();
  const [name, setName] = useState(dashboard?.name ?? "");
  const [description, setDescription] = useState(dashboard?.description ?? "");
  return (
    <div className="max-w-xl space-y-4" data-testid="dashboard-form">
      <FormField label={t("queryPage.dash.name")} htmlFor={`${id}-name`} required>
        <Input id={`${id}-name`} value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
      </FormField>
      <FormField label={t("queryPage.descriptionField")} htmlFor={`${id}-description`}>
        <Input id={`${id}-description`} value={description} onChange={(e) => setDescription(e.target.value)} />
      </FormField>
      <div className="flex gap-2">
        <BusyButton disabled={!name.trim()} onAction={() => onSave({ name: name.trim(), description: description.trim() })}>{t("common.save")}</BusyButton>
        <Button variant="outline" onClick={onCancel}>{t("common.cancel")}</Button>
      </div>
    </div>
  );
}

function DashboardView({ id, onRenamed, onDeleted }: { id: string; onRenamed: () => Promise<unknown>; onDeleted: () => Promise<unknown> }) {
  const { t } = useI18n();
  const tq = (key: string, vars?: Record<string, string | number>) => t(`queryPage.${key}`, vars);
  const { confirm, dialog } = useConfirm();
  const [editing, setEditing] = useState(false);
  const [adding, setAdding] = useState(false);
  /** counts the refreshes: every widget loads its rows again */
  const [version, setVersion] = useState(0);
  const { data, error, reload } = useAnswer(useCallback(() => queryApi.dashboard(id), [id]));
  if (error && !data) return <LoadError error={error} onRetry={reload} />;
  if (!data) return <LoadingLine />;

  const remove = async () => {
    if (!(await confirm({ title: tq("dash.deleteTitle", { name: data.name }), body: tq("dash.deleteText"), confirmLabel: t("common.delete"), tone: "danger" }))) return;
    if ((await queryApi.deleteDashboard(id)).ok) await onDeleted();
  };
  const removeWidget = async (w: DashboardWidget) => {
    if (!(await confirm({ title: tq("dash.removeTitle", { name: w.title ?? "" }), body: tq("dash.removeText"), confirmLabel: t("common.remove"), tone: "danger" }))) return;
    if ((await queryApi.deleteWidget(id, w.id)).ok) await reload();
  };
  return (
    <div className="space-y-6 border-t border-foreground/25 pt-4" data-testid="dashboard">
      {dialog}
      {editing ? (
        <DashboardForm dashboard={data} onCancel={() => setEditing(false)} onSave={async (fields) => {
          if (!(await queryApi.updateDashboard(id, fields)).ok) return;
          setEditing(false);
          await Promise.all([reload(), onRenamed()]);
        }} />
      ) : (
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="break-words text-base font-semibold">{data.name}</h2>
            {data.description && <p className="break-words text-sm text-muted-foreground">{data.description}</p>}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {data.widgets.length > 0 && <RefreshButton onRefresh={async () => { const ok = await reload(); setVersion((v) => v + 1); return ok; }} />}
            <Button size="sm" variant="outline" onClick={() => setAdding(!adding)}><Plus aria-hidden="true" />{tq("dash.addWidget")}</Button>
            <Button size="icon-sm" variant="ghost" aria-label={tq("dash.edit")} title={tq("dash.edit")} onClick={() => setEditing(true)}><Pencil aria-hidden="true" /></Button>
            <BusyButton size="icon-sm" variant="ghost" className="hover:text-red-600 dark:hover:text-red-400" aria-label={tq("dash.delete")} title={tq("dash.delete")}
              icon={<Trash2 aria-hidden="true" />} onAction={remove} />
          </div>
        </div>
      )}
      {adding && <WidgetForm dashboard={data} onCancel={() => setAdding(false)} onAdded={async () => { setAdding(false); await reload(); }} />}
      {data.widgets.length === 0 ? <p className="text-sm text-muted-foreground">{tq("dash.noWidgets")}</p> : (
        <div className="grid grid-cols-1 gap-6 md:grid-cols-2 xl:grid-cols-3">
          {data.widgets.map((w) => <Widget key={w.id} dashboard={id} widget={w} version={version} onChanged={reload} onRemove={() => removeWidget(w)} />)}
        </div>
      )}
    </div>
  );
}

function VisualizationSelect({ id, value, onChange }: { id?: string; value: Visualization; onChange: (value: Visualization) => void }) {
  const { t } = useI18n();
  return (
    <select id={id} value={value} aria-label={id ? undefined : t("queryPage.dash.show")} onChange={(e) => onChange(e.target.value as Visualization)} className={SELECT_FIELD}>
      {(Object.keys(VISUALIZATIONS) as Visualization[]).map((v) => (
        <option key={v} value={v}>{t(`queryPage.viz.${v}`)}{NOT_YET.includes(v) ? ` ${t("queryPage.soon")}` : ""}</option>
      ))}
    </select>
  );
}

function WidgetForm({ dashboard, onAdded, onCancel }: { dashboard: Dashboard; onAdded: () => Promise<void>; onCancel: () => void }) {
  const { t } = useI18n();
  const tq = (key: string) => t(`queryPage.${key}`);
  const id = useId();
  const [title, setTitle] = useState("");
  const [query, setQuery] = useState<string | null>(null);
  const [show, setShow] = useState<Visualization>("table");
  // after the last one, unless another place is chosen
  const [place, setPlace] = useState(String(Math.max(0, ...dashboard.widgets.map((w) => w.position.y)) + 1));
  const add = async () => {
    if (!query) return;
    const added = await queryApi.addWidget(dashboard.id, {
      saved_query_id: query, title: title.trim(), visualization: show, position: { x: 0, y: Math.max(0, Math.trunc(Number(place) || 0)), w: 6, h: 4 },
    });
    if (added.ok) await onAdded();
  };
  return (
    <div className="max-w-xl space-y-4 border-t border-foreground/25 pt-4" data-testid="widget-form">
      <FormField label={tq("savedQuery")} required>
        <SavedQueryPick value={query} onChange={(picked, name) => { setQuery(picked); if (picked && !title.trim()) setTitle(name); }} />
      </FormField>
      <FormField label={tq("dash.widgetTitle")} htmlFor={`${id}-title`} required>
        <Input id={`${id}-title`} value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />
      </FormField>
      <div className="flex flex-wrap gap-4">
        <FormField label={tq("dash.show")} htmlFor={`${id}-show`}><VisualizationSelect id={`${id}-show`} value={show} onChange={setShow} /></FormField>
        <FormField label={tq("dash.position")} htmlFor={`${id}-place`} help={tq("dash.positionHelp")} className="w-56">
          <Input id={`${id}-place`} type="number" min={0} value={place} onChange={(e) => setPlace(e.target.value)} className="w-24" />
        </FormField>
      </div>
      <div className="flex gap-2">
        <BusyButton disabled={!title.trim() || !query} onAction={add}>{tq("add")}</BusyButton>
        <Button variant="outline" onClick={onCancel}>{t("common.cancel")}</Button>
      </div>
    </div>
  );
}

function Widget({ dashboard, widget: w, version, onChanged, onRemove }: {
  dashboard: string; widget: DashboardWidget; version: number; onChanged: () => Promise<unknown>; onRemove: () => Promise<void>;
}) {
  const { t } = useI18n();
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(w.title ?? "");
  const [show, setShow] = useState(w.visualization);
  const Icon = VISUALIZATIONS[w.visualization] ?? Table2;
  const name = w.title || w.query_name || "-";
  const save = async () => {
    if (!(await queryApi.updateWidget(dashboard, w.id, { title: title.trim(), visualization: show })).ok) return;
    setEditing(false);
    await onChanged();
  };
  return (
    <section className="min-w-0 border-t border-foreground/25 pt-3" data-testid="widget" aria-label={name}>
      {editing ? (
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <Input value={title} maxLength={200} aria-label={t("queryPage.dash.widgetTitle")} onChange={(e) => setTitle(e.target.value)} className="min-w-32 flex-1" />
          <VisualizationSelect value={show} onChange={setShow} />
          <BusyButton size="sm" disabled={!title.trim()} onAction={save}>{t("common.save")}</BusyButton>
          <Button size="sm" variant="outline" onClick={() => setEditing(false)}>{t("common.cancel")}</Button>
        </div>
      ) : (
        <div className="mb-2 flex items-center justify-between gap-2">
          <h3 className="flex min-w-0 items-center gap-2 text-sm font-medium">
            <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
            <span className="truncate" title={w.query_name ? `${name} - ${w.query_name}` : name}>{name}</span>
          </h3>
          <div className="flex shrink-0">
            <Button size="icon-xs" variant="ghost" aria-label={t("common.edit")} title={t("common.edit")}
              onClick={() => { setTitle(w.title ?? ""); setShow(w.visualization); setEditing(true); }}><Pencil aria-hidden="true" /></Button>
            <BusyButton size="icon-xs" variant="ghost" className="hover:text-red-600 dark:hover:text-red-400" aria-label={t("common.remove")} title={t("common.remove")}
              icon={<Trash2 aria-hidden="true" />} onAction={onRemove} />
          </div>
        </div>
      )}
      {!w.query_visible ? <Note text={t("queryPage.dash.hidden")} />
        : NOT_YET.includes(w.visualization) ? <Note text={t("queryPage.chartSoon")} />
          : <WidgetData dashboard={dashboard} widget={w} version={version} />}
    </section>
  );
}

const Note = ({ text }: { text: string }) => <p className="py-2 text-sm text-muted-foreground">{text}</p>;

function WidgetData({ dashboard, widget, version }: { dashboard: string; widget: DashboardWidget; version: number }) {
  const { t } = useI18n();
  const shown = useRef(true);
  useEffect(() => { shown.current = true; return () => { shown.current = false; }; }, []);
  const { data, error, reload } = useAnswer(useCallback(
    // eslint-disable-next-line react-hooks/exhaustive-deps -- a new version loads the rows again
    () => queryApi.widgetData(dashboard, widget.id, () => shown.current), [dashboard, widget.id, version]));
  if (error) return <LoadError error={error} onRetry={reload} />;
  if (!data) return <LoadingLine />;
  if (data.rows.length === 0) return <Note text={t("queryPage.noData")} />;
  return <WidgetContent show={widget.visualization} data={data} />;
}

function WidgetContent({ show, data }: { show: Visualization; data: QueryResult }) {
  const [first, second = first] = data.columns;
  if (show === "number") {
    const value = data.rows[0][first];
    return <p className="break-words py-4 text-4xl font-semibold tabular-nums">{typeof value === "number" ? formatNumber(value) : cellText(value)}</p>;
  }
  if (show === "list") {
    return (
      <ul className="list-inside list-disc space-y-1 text-sm marker:text-muted-foreground">
        {data.rows.slice(0, 20).map((r, i) => <li key={i} className="truncate" title={cellText(r[first])}>{cellText(r[first])}</li>)}
      </ul>
    );
  }
  if (show === "bar") {
    const top = Math.max(1, ...data.rows.map((r) => Number(r[second]) || 0));
    return (
      <div className="space-y-2">
        {data.rows.slice(0, 10).map((r, i) => (
          <div key={i} className="flex items-center gap-3 text-xs">
            <span className="w-32 shrink-0 truncate text-muted-foreground" title={cellText(r[first])}>{cellText(r[first])}</span>
            <div className="h-3 flex-1 overflow-hidden rounded-full bg-muted">
              <div className="h-full rounded-full bg-primary/70" style={{ width: `${Math.max(0, Number(r[second]) || 0) / top * 100}%` }} />
            </div>
            <span className="w-16 shrink-0 text-right tabular-nums">{typeof r[second] === "number" ? formatNumber(r[second]) : cellText(r[second])}</span>
          </div>
        ))}
      </div>
    );
  }
  return <ResultTable result={data} rows={25} className="max-h-64" />;
}
