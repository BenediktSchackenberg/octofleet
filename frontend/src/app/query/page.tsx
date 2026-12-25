"use client";

import {
  Play,
  Clock,
  Database,
  Table2,
  ChevronDown,
  ChevronRight,
  Bookmark,
  Zap,
  Download,
  Copy,
  Terminal,
  Loader2,
  AlertCircle,
  CheckCircle2,
  Wifi,
  X,
  Filter,
  Save,
  Calendar,
  LayoutDashboard,
  Activity,
} from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { useQueryEngine, OP_LABELS, type TabId } from "@/hooks/useQueryEngine";
import { DashboardsTab } from "@/components/query/dashboards-tab";
import { HistoryTab } from "@/components/query/history-tab";
import { SavedQueryForm } from "@/components/query/saved-query-form";
import { SavedTab } from "@/components/query/saved-tab";
import { SchedulesTab } from "@/components/query/schedules-tab";
import { BusyButton } from "@/components/ui/busy-button";
import { StandardPage } from "@/components/ui/StandardPage";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useI18n } from "@/lib/i18n-context";
import { formatNumber } from "@/lib/format";
import { queryApi, type SavedFields } from "@/lib/query-api";

// ─── Component ───────────────────────────────────────────────────────

/** The server's table groups (TABLE_CATEGORIES in query_engine.py) are fixed English names: translated by
 *  queryPage.tableGroups.<name in lower case, letters only>; an unknown group is shown as sent. */
function tableGroupLabel(t: (key: string) => string, name: string): string {
  const key = `queryPage.tableGroups.${name.toLowerCase().replace(/[^a-z]/g, "")}`;
  const text = t(key);
  return text === key ? name : text;
}

export default function QueryEnginePage() {
  const { t } = useI18n();
  const tq = (key: string, vars?: Record<string, string | number>) => t(`queryPage.${key}`, vars);
  /** Columns, filters and sort order belong to the table before */
  const chooseTable = (table: string) => {
    setSelectedTable(table);
    setOpenedSaved(null);
    setSelectedJoin("");
    setSelectedColumns([]);
    setWhereClauses([]);
    setOrderBy("");
    setGroupBy("");
  };
  const q = useQueryEngine();
  const joinable = q.schema.flatMap((c) => c.tables).find((tbl) => tbl.name === q.selectedTable)?.joins ?? [];
  const {
    schema, templates, expandedCat, setExpandedCat, expandedTable, setExpandedTable,
    selectedTable, setSelectedTable, selectedJoin, setSelectedJoin,
    selectedColumns, setSelectedColumns, whereClauses, setWhereClauses,
    orderBy, setOrderBy, orderDir, setOrderDir, limit, setLimit,
    groupBy, setGroupBy,
    result, loading, error,
    liveCommand, setLiveCommand,
    liveResults, liveRunning, executeLiveQuery,
    activeTab, setActiveTab,
    stats, loadStats,
    allColumns,
    buildCurrentDSL, executeQuery, loadTemplate, openQuery, openedSaved, setOpenedSaved,
    addWhere, removeWhere, updateWhere,
    exportCsv, copyJson,
  } = q;
  const [showSaveForm, setShowSaveForm] = useState(false);
  // the numbers above the tabs follow every run and every tab
  useEffect(() => { void loadStats(); }, [loadStats, activeTab, result]);

  const saveCurrent = async (fields: Omit<SavedFields, "query_dsl">) => {
    const saved = await queryApi.save({ ...fields, query_dsl: buildCurrentDSL() });
    if (!saved.data) return;
    setShowSaveForm(false);
    setOpenedSaved({ id: saved.data.id, name: fields.name });
    toast.success(tq("savedToast", { name: fields.name }));
  };
  const saveChanges = async () => {
    if (!openedSaved || !(await queryApi.updateSaved(openedSaved.id, { query_dsl: buildCurrentDSL() })).ok) return;
    toast.success(tq("savedToast", { name: openedSaved.name }));
  };

  // ─── Render ──────────────────────────────────────────────────────

  return (
    <StandardPage
      title={tq("title")}
      description={tq("description")}
      icon={<Terminal className="h-6 w-6" />}
      actions={
        result ? (
          <span className="text-xs text-muted-foreground">
            {tq("rowsIn", { count: result.rowCount, ms: formatNumber(result.executionMs) })}
          </span>
        ) : undefined
      }
    >
      <div>

        <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as TabId)} className="mb-4">
          <TabsList variant="line">
            {(
              [
                { id: "builder" as TabId, icon: Database },
                { id: "live" as TabId, icon: Wifi },
                { id: "templates" as TabId, icon: Bookmark },
                { id: "history" as TabId, icon: Clock },
                { id: "saved" as TabId, icon: Save },
                { id: "schedules" as TabId, icon: Calendar },
                { id: "dashboards" as TabId, icon: LayoutDashboard },
              ]
            ).map((tab) => (
              <TabsTrigger key={tab.id} value={tab.id}><tab.icon aria-hidden="true" />{tq(`tabs.${tab.id}`)}</TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        {/* Stats Bar */}
        {stats && (
          <div className="mb-6 flex flex-wrap gap-6" data-testid="query-stats">
            <div className="flex items-center gap-2 text-xs">
              <Activity className="h-3.5 w-3.5 text-primary" />
              <span className="text-muted-foreground">{tq("stats.total")}</span>
              <span className="text-foreground font-semibold">{formatNumber(stats.totalQueries)}</span>
            </div>
            <div className="flex items-center gap-2 text-xs">
              <Clock className="h-3.5 w-3.5 text-primary" />
              <span className="text-muted-foreground">{tq("stats.avg")}</span>
              <span className="text-foreground font-semibold">{tq("ms", { ms: formatNumber(stats.avgRuntimeMs) })}</span>
            </div>
            <div className="flex items-center gap-2 text-xs">
              <Zap className="h-3.5 w-3.5 text-primary" />
              <span className="text-muted-foreground">{tq("stats.today")}</span>
              <span className="text-foreground font-semibold">{formatNumber(stats.queriesToday)}</span>
            </div>
            {stats.topTables.length > 0 && (
              <div className="flex items-center gap-2 text-xs">
                <Table2 className="h-3.5 w-3.5 text-primary" />
                <span className="text-muted-foreground">{tq("stats.top")}</span>
                <span className="text-foreground font-semibold">{stats.topTables[0].table}</span>
              </div>
            )}
          </div>
        )}

        <div className="grid grid-cols-12 gap-6">
          {/* ─── Left Sidebar: Schema Browser, for the builder ──── */}
          {activeTab === "builder" && <div className="col-span-3">
            <div className="overflow-hidden border-t border-foreground/25">
              <div className="p-3 border-b border-border flex items-center gap-2">
                <Database className="h-4 w-4 text-primary" />
                <span className="text-sm font-semibold">{tq("schema")}</span>
              </div>
              <div className="max-h-[calc(100vh-280px)] overflow-y-auto">
                {schema.map((cat) => (
                  <div key={cat.name}>
                    <button
                      onClick={() => setExpandedCat(expandedCat === cat.name ? null : cat.name)}
                      className="w-full flex items-center gap-2 px-3 py-2 hover:bg-muted text-sm text-left"
                    >
                      {expandedCat === cat.name ? (
                        <ChevronDown className="h-3 w-3 text-muted-foreground" />
                      ) : (
                        <ChevronRight className="h-3 w-3 text-muted-foreground" />
                      )}
                      <span className="text-foreground font-medium">{tableGroupLabel(t, cat.name)}</span>
                      <span className="text-muted-foreground/70 text-xs ml-auto">{cat.tables.length}</span>
                    </button>
                    {expandedCat === cat.name &&
                      cat.tables.map((table) => (
                        <div key={table.name}>
                          <button
                            onClick={() => {
                              setExpandedTable(expandedTable === table.name ? null : table.name);
                              if (selectedTable !== table.name) chooseTable(table.name);
                            }}
                            className={`w-full flex items-center gap-2 pl-8 pr-3 py-1.5 hover:bg-muted text-xs text-left ${
                              selectedTable === table.name ? "bg-muted text-foreground" : "text-muted-foreground"
                            }`}
                          >
                            <Table2 className="h-3 w-3" />
                            {table.name}
                          </button>
                          {expandedTable === table.name && (
                            <div className="pl-12 pr-3 py-1 space-y-0.5">
                              {table.columns.map((col) => (
                                <div
                                  key={col.name}
                                  className="flex items-center gap-2 text-xs text-muted-foreground py-0.5 cursor-pointer hover:text-foreground"
                                  onClick={() => {
                                    if (!selectedColumns.includes(col.name)) {
                                      setSelectedColumns([...selectedColumns, col.name]);
                                    }
                                  }}
                                  title={col.description}
                                >
                                  <span className="text-cyan-600 font-mono text-[10px] w-12 truncate">{col.type}</span>
                                  <span>{col.name}</span>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      ))}
                  </div>
                ))}
              </div>
            </div>
          </div>}

          {/* ─── Main Content ──────────────────────────────────── */}
          <div className={`${activeTab === "builder" ? "col-span-9" : "col-span-12"} min-w-0 space-y-4`}>
            {/* Builder Tab */}
            {activeTab === "builder" && (
              <>
                {/* Query Builder Card */}
                <div className="space-y-4">
                  {/* Table + Join */}
                  <div className="grid grid-cols-3 gap-4">
                    <div>
                      <label className="text-xs text-muted-foreground mb-1 block">FROM</label>{/* i18n-ignore: SQL keyword */}
                      <select
                        value={selectedTable}
                        onChange={(e) => {
                          chooseTable(e.target.value);
                        }}
                        className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground"
                      >
                        {schema
                          .flatMap((c) => c.tables)
                          .map((tbl) => (
                            <option key={tbl.name} value={tbl.name}>
                              {tbl.name}
                            </option>
                          ))}
                      </select>
                    </div>
                    <div>
                      <label className="text-xs text-muted-foreground mb-1 block">JOIN {tq("optional")}</label>{/* i18n-ignore: SQL keyword */}
                      <select
                        value={selectedJoin}
                        onChange={(e) => setSelectedJoin(e.target.value)}
                        className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground"
                      >
                        <option value="">{tq("noJoin")}</option>
                        {schema
                          .flatMap((c) => c.tables)
                          .filter((tbl) => joinable.includes(tbl.name))
                          .map((tbl) => (
                            <option key={tbl.name} value={tbl.name}>
                              {tbl.name}
                            </option>
                          ))}
                      </select>
                    </div>
                    <div>
                      <label className="text-xs text-muted-foreground mb-1 block">LIMIT</label>{/* i18n-ignore: SQL keyword */}
                      <select
                        value={limit}
                        onChange={(e) => setLimit(Number(e.target.value))}
                        className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground"
                      >
                        {[...new Set([10, 25, 50, 100, 250, 500, 1000, 5000, 10000, limit])].sort((a, b) => a - b).map((n) => (
                          <option key={n} value={n}>
                            {tq("rows", { count: n })}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>

                  {/* Selected Columns */}
                  <div>
                    <label className="text-xs text-muted-foreground mb-1 block">SELECT {tq("selectHint")}</label>{/* i18n-ignore: SQL keyword */}
                    <div className="flex flex-wrap gap-1.5 min-h-[32px] bg-muted rounded p-2">
                      {selectedColumns.length === 0 && (
                        <span className="text-xs text-muted-foreground italic">{tq("allColumns")}</span>
                      )}
                      {selectedColumns.map((col) => (
                        <span
                          key={col}
                          className="flex items-center gap-1 bg-primary/10 text-primary text-xs px-2 py-0.5 rounded"
                        >
                          {col}
                          <X
                            className="h-3 w-3 cursor-pointer hover:text-red-400"
                            onClick={() => setSelectedColumns(selectedColumns.filter((c) => c !== col))}
                          />
                        </span>
                      ))}
                    </div>
                  </div>

                  {/* Where Clauses */}
                  <div>
                    <div className="flex items-center justify-between mb-2">
                      <label className="text-xs text-muted-foreground">WHERE</label>{/* i18n-ignore: SQL keyword */}
                      <button
                        onClick={addWhere}
                        className="text-xs text-primary hover:underline flex items-center gap-1"
                      >
                        <Filter className="h-3 w-3" aria-hidden="true" /> {tq("addFilter")}
                      </button>
                    </div>
                    {whereClauses.map((w, i) => (
                      <div key={i} className="flex gap-2 mb-2">
                        <select
                          value={w.field}
                          onChange={(e) => updateWhere(i, { field: e.target.value })}
                          className="bg-background border rounded-md px-2 py-1.5 text-xs text-foreground flex-1"
                        >
                          {allColumns.map((c) => (
                            <option key={`${c.table}.${c.name}`} value={c.name}>
                              {c.name}
                            </option>
                          ))}
                        </select>
                        <select
                          value={w.op}
                          onChange={(e) => updateWhere(i, { op: e.target.value })}
                          className="bg-background border rounded-md px-2 py-1.5 text-xs text-foreground w-32"
                        >
                          {Object.keys(OP_LABELS).map((op) => (
                            <option key={op} value={op}>
                              {tq(`ops.${op}`)}
                            </option>
                          ))}
                        </select>
                        {w.op !== "is_null" && w.op !== "is_not_null" && (
                          <input
                            type="text"
                            value={String(w.value ?? "")}
                            onChange={(e) => updateWhere(i, { value: e.target.value })}
                            placeholder={tq("value")}
                            className="bg-background border rounded-md px-2 py-1.5 text-xs text-foreground flex-1"
                          />
                        )}
                        <button
                          onClick={() => removeWhere(i)}
                          className="text-muted-foreground/70 hover:text-red-400 p-1"
                        >
                          <X className="h-4 w-4" />
                        </button>
                      </div>
                    ))}
                  </div>

                  {/* Order + Group */}
                  <div className="grid grid-cols-3 gap-4">
                    <div>
                      <label className="text-xs text-muted-foreground mb-1 block">ORDER BY</label>{/* i18n-ignore: SQL keyword */}
                      <select
                        value={orderBy}
                        onChange={(e) => setOrderBy(e.target.value)}
                        className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground"
                      >
                        <option value="">{tq("none")}</option>
                        {allColumns.map((c) => (
                          <option key={c.name} value={c.name}>
                            {c.name}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label className="text-xs text-muted-foreground mb-1 block">{tq("direction")}</label>
                      <select
                        value={orderDir}
                        onChange={(e) => setOrderDir(e.target.value)}
                        className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground"
                      >
                        <option value="ASC">{tq("asc")}</option>
                        <option value="DESC">{tq("desc")}</option>
                      </select>
                    </div>
                    <div>
                      <label className="text-xs text-muted-foreground mb-1 block">GROUP BY</label>{/* i18n-ignore: SQL keyword */}
                      <input
                        type="text"
                        value={groupBy}
                        onChange={(e) => setGroupBy(e.target.value)}
                        placeholder="os_name, os_version" /* i18n-ignore */
                        className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground"
                      />
                    </div>
                  </div>

                  {/* Execute Button */}
                  <div className="flex flex-wrap gap-3 pt-2">
                    <button
                      onClick={() => executeQuery()}
                      disabled={loading}
                      className="flex items-center gap-2 bg-primary hover:bg-primary/90 disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted text-primary-foreground px-6 py-2.5 rounded-lg font-medium transition-colors"
                    >
                      {loading ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <Play className="h-4 w-4" />
                      )}
                      {tq("execute")}
                    </button>
                    <button
                      onClick={() => setShowSaveForm(true)}
                      className="flex items-center gap-2 bg-muted hover:bg-muted text-foreground px-4 py-2.5 rounded-lg text-sm transition-colors"
                    >
                      <Save className="h-4 w-4" aria-hidden="true" /> {tq("saveQuery")}
                    </button>
                    {openedSaved && (
                      <BusyButton variant="outline" className="h-auto min-w-0 max-w-xs py-2.5" title={openedSaved.name} onAction={saveChanges}>
                        <span className="truncate">{tq("saveChanges", { name: openedSaved.name })}</span>
                      </BusyButton>
                    )}
                    {result && (
                      <>
                        <button
                          onClick={exportCsv}
                          className="flex items-center gap-2 bg-muted hover:bg-muted text-foreground px-4 py-2.5 rounded-lg text-sm transition-colors"
                        >
                          <Download className="h-4 w-4" /> CSV{/* i18n-ignore: file format name */}
                        </button>
                        <button
                          onClick={copyJson}
                          className="flex items-center gap-2 bg-muted hover:bg-muted text-foreground px-4 py-2.5 rounded-lg text-sm transition-colors"
                        >
                          <Copy className="h-4 w-4" /> JSON{/* i18n-ignore: file format name */}
                        </button>
                      </>
                    )}
                  </div>
                </div>

                {showSaveForm && (
                  <div className="space-y-4 border-t border-foreground/25 pt-4">
                    <h2 className="text-base font-semibold">{tq("saveCurrent")}</h2>
                    <SavedQueryForm onSave={saveCurrent} onCancel={() => setShowSaveForm(false)} />
                  </div>
                )}

                {/* Error */}
                {error && (
                  <div className="bg-red-500/10 border border-red-500/30 rounded-lg p-4 flex items-center gap-3">
                    <AlertCircle className="h-5 w-5 text-red-400 flex-shrink-0" />
                    <span className="text-red-400 text-sm">{error}</span>
                  </div>
                )}

                {/* Results Table */}
                {result && (
                  <div className="overflow-hidden border-t border-foreground/25">
                    <div className="px-4 py-3 border-b border-border flex items-center justify-between">
                      <div className="flex items-center gap-3">
                        <CheckCircle2 className="h-4 w-4 text-green-400" />
                        <span className="text-sm text-foreground">
                          {tq("rowsReturned", { count: result.rowCount })}
                        </span>
                        <span className="text-xs text-muted-foreground/70">
                          {result.executionMs}ms
                        </span>
                      </div>
                      {result.sql && (
                        <code className="text-xs text-muted-foreground/70 font-mono max-w-xl truncate block" title={result.sql}>
                          {result.sql}
                        </code>
                      )}
                    </div>
                    <div className="overflow-x-auto max-h-[500px] overflow-y-auto">
                      <table className="w-full text-sm">
                        <thead className="bg-muted/50 sticky top-0">
                          <tr>
                            <th className="px-3 py-2 text-left text-xs text-muted-foreground font-medium w-10">#</th>
                            {result.columns.map((col) => (
                              <th
                                key={col}
                                className="px-3 py-2 text-left text-xs text-muted-foreground font-medium cursor-pointer hover:text-primary"
                                onClick={() => {
                                  setOrderBy(col);
                                  setOrderDir(orderDir === "ASC" ? "DESC" : "ASC");
                                }}
                              >
                                {col}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-border/50">
                          {result.rows.map((row, i) => (
                            <tr key={i} className="hover:bg-muted/30">
                              <td className="px-3 py-1.5 text-xs text-muted-foreground/70">{i + 1}</td>
                              {result.columns.map((col) => {
                                const val = row[col];
                                const display =
                                  val === null || val === undefined
                                    ? "-"
                                    : typeof val === "object"
                                    ? JSON.stringify(val)
                                    : String(val);
                                return (
                                  <td
                                    key={col}
                                    className="px-3 py-1.5 text-xs text-foreground font-mono max-w-xs truncate"
                                    title={display}
                                  >
                                    {val === null || val === undefined ? (
                                      <span className="text-muted-foreground/70 italic">null{/* i18n-ignore: JSON literal value */}</span>
                                    ) : typeof val === "boolean" ? (
                                      <span className={val ? "text-green-400" : "text-red-400"}>
                                        {val ? "true" : "false"}{/* i18n-ignore: JSON literal value */}
                                      </span>
                                    ) : (
                                      display.length > 80 ? display.slice(0, 80) + "…" : display
                                    )}
                                  </td>
                                );
                              })}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </>
            )}

            {/* Live Query Tab */}
            {activeTab === "live" && (
              <div className="space-y-4">
                <div className="border-t border-foreground/25 pt-4">
                  <div className="flex items-center gap-2 mb-4">
                    <Zap className="h-5 w-5 text-yellow-400" />
                    <h2 className="text-base font-semibold">{tq("live.title")}</h2>
                    <span className="text-xs text-amber-600 dark:text-amber-500">{tq("live.beta")}</span>
                  </div>
                  <p className="text-xs text-muted-foreground mb-4">
                    {tq("live.text")}
                  </p>
                  <div className="flex gap-3">
                    <select
                      value={liveCommand}
                      onChange={(e) => setLiveCommand(e.target.value)}
                      className="bg-background border rounded-md px-3 py-2 text-sm text-foreground"
                    >
                      <option value="processes">{tq("live.processes")}</option>
                      <option value="services">{tq("live.services")}</option>
                      <option value="ports">{tq("live.ports")}</option>
                      <option value="env">{tq("live.env")}</option>
                      <option value="files">{tq("live.files")}</option>
                      <option value="hotfixes">{tq("live.hotfixes")}</option>
                    </select>
                    <button
                      onClick={executeLiveQuery}
                      disabled={liveRunning}
                      className="flex items-center gap-2 bg-yellow-600 hover:bg-yellow-500 disabled:bg-muted text-white px-5 py-2 rounded-lg font-medium transition-colors"
                    >
                      {liveRunning ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <Wifi className="h-4 w-4" />
                      )}
                      {tq("live.run")}
                    </button>
                  </div>
                </div>

                {/* Live Results */}
                {liveResults.length > 0 && (
                  <div className="space-y-3">
                    {liveResults.map((lr, i) => (
                      <div key={i} className="overflow-hidden border-t border-foreground/25">
                        <div className="px-4 py-2 border-b border-border flex items-center gap-2">
                          <div className={`h-2 w-2 rounded-full ${lr.error ? "bg-red-500" : "bg-green-500"}`} />
                          <span className="text-sm font-medium text-foreground">{lr.hostname}</span>
                          <span className="text-xs text-muted-foreground/70">{lr.nodeId}</span>
                          {lr.error && <span className="text-xs text-red-400 ml-auto">{lr.error}</span>}
                        </div>
                        {lr.data && lr.data.length > 0 && (
                          <div className="overflow-x-auto max-h-48">
                            <table className="w-full text-xs">
                              <thead className="bg-muted/50">
                                <tr>
                                  {Object.keys(lr.data[0]).map((k) => (
                                    <th key={k} className="px-3 py-1.5 text-left text-muted-foreground font-medium">
                                      {k}
                                    </th>
                                  ))}
                                </tr>
                              </thead>
                              <tbody>
                                {lr.data.slice(0, 25).map((row, j) => (
                                  <tr key={j} className="border-t border-border/30">
                                    {Object.values(row).map((v, k) => (
                                      <td key={k} className="px-3 py-1 text-muted-foreground font-mono">
                                        {String(v ?? "-")}
                                      </td>
                                    ))}
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}

                {liveRunning && (
                  <div className="flex items-center gap-3 text-muted-foreground text-sm">
                    <Loader2 className="h-4 w-4 animate-spin text-yellow-400" />
                    {tq("live.waiting")}
                  </div>
                )}

                {error && (
                  <div className="bg-red-500/10 border border-red-500/30 rounded-lg p-4 flex items-center gap-3">
                    <AlertCircle className="h-5 w-5 text-red-400" />
                    <span className="text-red-400 text-sm">{error}</span>
                  </div>
                )}
              </div>
            )}

            {/* Templates Tab */}
            {activeTab === "templates" && (
              <div className="grid grid-cols-2 gap-3">
                {templates.map((tpl) => (
                  <button
                    key={tpl.id}
                    onClick={() => loadTemplate(tpl)}
                    className="group border-b py-3 text-left hover:bg-muted/40"
                  >
                    <div className="flex items-center justify-between mb-2">
                      <h3 className="text-sm font-semibold text-foreground group-hover:text-primary transition-colors">
                        {tpl.name}
                      </h3>
                      <span className="text-[10px] bg-muted text-muted-foreground px-2 py-0.5 rounded">
                        {tpl.category}
                      </span>
                    </div>
                    <p className="text-xs text-muted-foreground">{tpl.description}</p>
                    <div className="mt-2 text-[10px] font-mono text-muted-foreground/70">
                      FROM {tpl.query.from}{/* i18n-ignore: SQL keyword */}
                      {tpl.query.joins?.map((j) => ` JOIN ${j.table}`)}{/* i18n-ignore: SQL keyword */}
                      {tpl.query.where && ` WHERE ${tq("filters", { count: tpl.query.where.length })}`}{/* i18n-ignore: SQL keyword */}
                    </div>
                  </button>
                ))}
              </div>
            )}

            {activeTab === "history" && <HistoryTab onOpen={openQuery} onCleared={loadStats} />}
            {activeTab === "saved" && <SavedTab onOpen={(saved) => openQuery(saved.query_dsl, saved)} onRan={loadStats}
              onSaveCurrent={() => { setShowSaveForm(true); setActiveTab("builder"); }} />}
            {activeTab === "schedules" && <SchedulesTab />}
            {activeTab === "dashboards" && <DashboardsTab />}
          </div>
        </div>
      </div>
    </StandardPage>
  );
}
