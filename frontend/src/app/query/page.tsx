"use client";

import {
  Search,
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
  BarChart3,
  Save,
  Calendar,
  LayoutDashboard,
  Eye,
  EyeOff,
  Pencil,
  Trash2,
  Plus,
  ToggleLeft,
  ToggleRight,
  Hash,
  List,
  PieChart,
  TrendingUp,
  Activity,
} from "lucide-react";
import {
  useQueryEngine,
  OP_LABELS, CRON_PRESETS, formatTime,
  type QueryResult, type DashboardWidget, type TabId,
} from "@/hooks/useQueryEngine";
import { StandardPage } from "@/components/ui/StandardPage";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useI18n } from "@/lib/i18n-context";
import { formatNumber } from "@/lib/format";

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
    setSelectedJoin("");
    setSelectedColumns([]);
    setWhereClauses([]);
    setOrderBy("");
    setGroupBy("");
  };
  const cronLabel = (cron: string) => {
    const i = CRON_PRESETS.findIndex((p) => p.value === cron);
    return i >= 0 ? tq(`cron.${i}`) : cron;
  };
  const q = useQueryEngine();
  const joinable = q.schema.flatMap((c) => c.tables).find((tbl) => tbl.name === q.selectedTable)?.joins ?? [];
  const {
    schema, templates, expandedCat, setExpandedCat, expandedTable, setExpandedTable,
    selectedTable, setSelectedTable, selectedJoin, setSelectedJoin,
    selectedColumns, setSelectedColumns, whereClauses, setWhereClauses,
    orderBy, setOrderBy, orderDir, setOrderDir, limit, setLimit,
    groupBy, setGroupBy,
    result, loading, error, setError,
    liveMode, setLiveMode, liveCommand, setLiveCommand,
    liveResults, liveRunning, executeLiveQuery,
    history,
    activeTab, setActiveTab,
    stats,
    tableColumns, joinTableColumns, allColumns,
    buildCurrentDSL, executeQuery, loadTemplate, loadDSLIntoBuilder,
    addWhere, removeWhere, updateWhere,
    exportCsv, copyJson,
    savedQueries, savedSearch, setSavedSearch,
    savedCategoryFilter, setSavedCategoryFilter,
    savedLoading, showSaveForm, setShowSaveForm,
    saveForm, setSaveForm, savedRunResult, setSavedRunResult,
    editingSaved, setEditingSaved,
    saveCurrent, deleteSaved, duplicateSaved,
    runSaved, togglePublic, updateSavedQuery,
    schedules, schedulesLoading, showScheduleForm, setShowScheduleForm,
    scheduleForm, setScheduleForm, expandedSchedule, setExpandedSchedule,
    scheduleResults,
    createSchedule, deleteSchedule, toggleSchedule, runScheduleNow, fetchScheduleResults,
    dashboards, selectedDashboard, setSelectedDashboard,
    dashboardsLoading, showDashboardForm, setShowDashboardForm,
    dashboardForm, setDashboardForm, showWidgetForm, setShowWidgetForm,
    widgetForm, setWidgetForm, editingDashboard, setEditingDashboard,
    editingWidget, setEditingWidget,
    createDashboard, deleteDashboard, updateDashboard,
    addWidget, removeWidget, updateWidget,
    loadDashboard,
    historyEntries, historyLoading, expandedHistorySql, setExpandedHistorySql,
    clearHistory, saveHistoryAsSaved,
  } = q;

  // ─── Widget Renderer ────────────────────────────────────────────

  const renderWidgetContent = (w: DashboardWidget) => {
    const data = w.data;
    if (!data || !data.rows || data.rows.length === 0) {
      return <p className="py-2 text-sm text-muted-foreground">{tq("noData")}</p>;
    }
    const cols = data.columns || Object.keys(data.rows[0]);

    switch (w.visualization) {
      case "number": {
        const val = data.rows[0][cols[0]];
        return (
          <div className="flex items-center justify-center py-6">
            <span className="text-5xl font-bold text-primary">{String(val ?? "-")}</span>
          </div>
        );
      }
      case "bar": {
        const labelCol = cols[0];
        const valCol = cols[1] || cols[0];
        const maxVal = Math.max(...data.rows.map(r => Number(r[valCol]) || 0), 1);
        return (
          <div className="space-y-2 py-2">
            {data.rows.slice(0, 10).map((r, i) => (
              <div key={i} className="flex items-center gap-3">
                <span className="text-xs text-muted-foreground w-32 truncate">{String(r[labelCol] ?? "")}</span>
                <div className="flex-1 bg-muted rounded-full h-4 overflow-hidden">
                  <div className="bg-cyan-500/60 h-full rounded-full" style={{ width: `${(Number(r[valCol]) || 0) / maxVal * 100}%` }} />
                </div>
                <span className="text-xs text-muted-foreground w-16 text-right">{String(r[valCol] ?? "")}</span>
              </div>
            ))}
          </div>
        );
      }
      case "list": {
        const col = cols[0];
        return (
          <ul className="space-y-1 py-2">
            {data.rows.slice(0, 20).map((r, i) => (
              <li key={i} className="text-sm text-foreground flex items-center gap-2">
                <span className="text-primary">•</span>
                {String(r[col] ?? "-")}
              </li>
            ))}
          </ul>
        );
      }
      case "pie":
      case "line":
        return (
          <p className="flex items-center gap-2 py-2 text-sm text-muted-foreground">
            <TrendingUp className="h-4 w-4" aria-hidden="true" />{tq("chartSoon")}
          </p>
        );
      case "table":
      default:
        return (
          <div className="overflow-x-auto max-h-64">
            <table className="w-full text-xs">
              <thead className="bg-muted/50 sticky top-0">
                <tr>
                  {cols.map(c => <th key={c} className="px-2 py-1.5 text-left text-muted-foreground font-medium">{c}</th>)}
                </tr>
              </thead>
              <tbody className="divide-y divide-border/30">
                {data.rows.slice(0, 25).map((r, i) => (
                  <tr key={i} className="hover:bg-muted/20">
                    {cols.map(c => (
                      <td key={c} className="px-2 py-1 text-muted-foreground font-mono truncate max-w-[200px]">{String(r[c] ?? "-")}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
    }
  };

  const vizIcon = (v: string) => {
    switch (v) {
      case "number": return <Hash className="h-3.5 w-3.5" />;
      case "bar": return <BarChart3 className="h-3.5 w-3.5" />;
      case "list": return <List className="h-3.5 w-3.5" />;
      case "pie": return <PieChart className="h-3.5 w-3.5" />;
      case "line": return <TrendingUp className="h-3.5 w-3.5" />;
      default: return <Table2 className="h-3.5 w-3.5" />;
    }
  };

  // ─── Render ──────────────────────────────────────────────────────

  const categories = [...new Set(savedQueries.map(s => s.category).filter(Boolean))];

  return (
    <StandardPage
      title={tq("title")}
      description={tq("description")}
      icon={<Terminal className="h-6 w-6" />}
      actions={
        result ? (
          <span className="text-xs text-muted-foreground">
            {tq("rowsIn", { count: result.rowCount, ms: result.executionMs })}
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
          <div className="mb-6 flex flex-wrap gap-6">
            <div className="flex items-center gap-2 text-xs">
              <Activity className="h-3.5 w-3.5 text-primary" />
              <span className="text-muted-foreground">{tq("stats.total")}</span>
              <span className="text-foreground font-semibold">{formatNumber(stats.total_queries)}</span>
            </div>
            <div className="flex items-center gap-2 text-xs">
              <Clock className="h-3.5 w-3.5 text-primary" />
              <span className="text-muted-foreground">{tq("stats.avg")}</span>
              <span className="text-foreground font-semibold">{stats.avg_runtime_ms}ms</span>
            </div>
            <div className="flex items-center gap-2 text-xs">
              <Zap className="h-3.5 w-3.5 text-primary" />
              <span className="text-muted-foreground">{tq("stats.today")}</span>
              <span className="text-foreground font-semibold">{stats.queries_today}</span>
            </div>
            {stats.top_table && (
              <div className="flex items-center gap-2 text-xs">
                <Table2 className="h-3.5 w-3.5 text-primary" />
                <span className="text-muted-foreground">{tq("stats.top")}</span>
                <span className="text-foreground font-semibold">{stats.top_table}</span>
              </div>
            )}
          </div>
        )}

        <div className="grid grid-cols-12 gap-6">
          {/* ─── Left Sidebar: Schema Browser ──────────────────── */}
          <div className="col-span-3">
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
          </div>

          {/* ─── Main Content ──────────────────────────────────── */}
          <div className="col-span-9 space-y-4">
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
                        {[10, 25, 50, 100, 250, 500, 1000, 5000, 10000].map((n) => (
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
                            value={String(w.value)}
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
                  <div className="flex gap-3 pt-2">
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

                {/* Save Form Modal */}
                {showSaveForm && (
                  <div className="space-y-3 border-t border-foreground/25 pt-4">
                    <div className="flex items-center justify-between">
                      <h3 className="text-sm font-semibold text-foreground">{tq("saveCurrent")}</h3>
                      <button onClick={() => setShowSaveForm(false)} className="text-muted-foreground hover:text-foreground"><X className="h-4 w-4" /></button>
                    </div>
                    <input
                      type="text"
                      placeholder={tq("queryName")}
                      value={saveForm.name}
                      onChange={(e) => setSaveForm({ ...saveForm, name: e.target.value })}
                      className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground"
                    />
                    <input
                      type="text"
                      placeholder={tq("descriptionField")}
                      value={saveForm.description}
                      onChange={(e) => setSaveForm({ ...saveForm, description: e.target.value })}
                      className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground"
                    />
                    <div className="grid grid-cols-2 gap-3">
                      <input
                        type="text"
                        placeholder={tq("category")}
                        value={saveForm.category}
                        onChange={(e) => setSaveForm({ ...saveForm, category: e.target.value })}
                        className="bg-background border rounded-md px-3 py-2 text-sm text-foreground"
                      />
                      <input
                        type="text"
                        placeholder={tq("tags")}
                        value={saveForm.tags}
                        onChange={(e) => setSaveForm({ ...saveForm, tags: e.target.value })}
                        className="bg-background border rounded-md px-3 py-2 text-sm text-foreground"
                      />
                    </div>
                    <div className="flex items-center gap-2">
                      <button onClick={() => setSaveForm({ ...saveForm, is_public: !saveForm.is_public })} className="text-muted-foreground hover:text-foreground">
                        {saveForm.is_public ? <Eye className="h-4 w-4" /> : <EyeOff className="h-4 w-4" />}
                      </button>
                      <span className="text-xs text-muted-foreground">{saveForm.is_public ? tq("public") : tq("private")}</span>
                    </div>
                    <button
                      onClick={saveCurrent}
                      disabled={!saveForm.name}
                      className="bg-primary hover:bg-primary/90 disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted text-primary-foreground px-4 py-2 rounded-lg text-sm font-medium"
                    >
                      {t("common.save")}
                    </button>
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
                      {result.query && (
                        <code className="text-xs text-muted-foreground/70 font-mono max-w-xl truncate block">
                          {result.query}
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

            {/* ─── History Tab (Enhanced) ──────────────────────── */}
            {activeTab === "history" && (
              <div className="space-y-4">
                <div className="overflow-hidden border-t border-foreground/25">
                  <div className="px-4 py-3 border-b border-border flex items-center justify-between">
                    <h3 className="text-sm font-semibold text-foreground">{tq("history.title")}</h3>
                    <div className="flex gap-2">
                      {historyLoading && <Loader2 className="h-4 w-4 animate-spin text-primary" />}
                      <button onClick={clearHistory} className="text-xs text-red-400 hover:text-red-300 flex items-center gap-1">
                        <Trash2 className="h-3 w-3" aria-hidden="true" /> {tq("history.clear")}
                      </button>
                    </div>
                  </div>
                  {historyEntries.length === 0 && !historyLoading ? (
                    <div className="p-8 text-center text-muted-foreground/70 text-sm">
                      {tq("history.empty")}
                    </div>
                  ) : (
                    <div className="divide-y divide-border/50">
                      {historyEntries.map((h) => (
                        <div key={h.id} className="px-4 py-3 hover:bg-muted/20 transition-colors">
                          <div className="flex items-center justify-between">
                            <div className="flex items-center gap-3 flex-1 min-w-0">
                              <span className={`px-2 py-0.5 rounded text-xs ${
                                h.status === "success" ? "bg-green-500/20 text-green-400" :
                                h.status === "error" ? "bg-red-500/20 text-red-400" :
                                "bg-zinc-500/20 text-muted-foreground"
                              }`}>{h.status}</span>
                              <code className="text-xs font-mono text-muted-foreground truncate">
                                FROM {h.query_dsl.from}{/* i18n-ignore: SQL keyword */}
                                {(h.query_dsl.joins?.map((j) => j.table) ?? (h.query_dsl.join ? [h.query_dsl.join] : [])).map((j) => ` JOIN ${j}`)}{/* i18n-ignore: SQL keyword */}
                                {h.query_dsl.where && ` WHERE ${tq("filters", { count: h.query_dsl.where.length })}`}{/* i18n-ignore: SQL keyword */}
                                {h.query_dsl.select && ` SELECT ${tq("cols", { count: h.query_dsl.select.length })}`}{/* i18n-ignore: SQL keyword */}
                              </code>
                            </div>
                            <div className="flex items-center gap-3 text-xs text-muted-foreground/70 flex-shrink-0 ml-4">
                              <span>{tq("rows", { count: h.row_count })}</span>
                              <span>{h.runtime_ms}ms</span>
                              <span>{formatTime(h.created_at)}</span>
                              <button
                                onClick={() => loadDSLIntoBuilder(h.query_dsl)}
                                className="text-primary hover:text-primary flex items-center gap-1"
                                title={tq("rerunHint")}
                              >
                                <Play className="h-3 w-3" aria-hidden="true" /> {tq("rerun")}
                              </button>
                              <button
                                onClick={() => saveHistoryAsSaved(h)}
                                className="text-primary hover:text-primary flex items-center gap-1"
                                title={tq("saveAs")}
                              >
                                <Save className="h-3 w-3" aria-hidden="true" /> {t("common.save")}
                              </button>
                            </div>
                          </div>
                          {/* Expandable SQL */}
                          {h.sql && (
                            <div className="mt-1">
                              <button
                                onClick={() => setExpandedHistorySql(expandedHistorySql === h.id ? null : h.id)}
                                className="text-[10px] text-muted-foreground/70 hover:text-muted-foreground flex items-center gap-1"
                              >
                                {expandedHistorySql === h.id ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
                                SQL{/* i18n-ignore: SQL keyword */}
                              </button>
                              {expandedHistorySql === h.id && (
                                <pre className="mt-1 text-[10px] font-mono text-muted-foreground bg-muted rounded p-2 overflow-x-auto">{h.sql}</pre>
                              )}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* ─── Saved Tab ───────────────────────────────────── */}
            {activeTab === "saved" && (
              <div className="space-y-4">
                {/* Search + Filter */}
                <div className="flex gap-3">
                  <div className="flex-1 relative">
                    <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
                    <input
                      type="text"
                      placeholder={tq("saved.search")} aria-label={tq("saved.search")}
                      value={savedSearch}
                      onChange={(e) => setSavedSearch(e.target.value)}
                      className="w-full rounded-md border bg-background py-2 pl-10 pr-4 text-sm"
                    />
                  </div>
                  <select
                    value={savedCategoryFilter}
                    onChange={(e) => setSavedCategoryFilter(e.target.value)}
                    className="rounded-md border bg-background px-3 py-2 text-sm"
                  >
                    <option value="">{tq("saved.allCategories")}</option>
                    {categories.map(c => <option key={c} value={c}>{c}</option>)}
                  </select>
                  <button
                    onClick={() => { setShowSaveForm(true); setActiveTab("builder"); }}
                    className="flex items-center gap-2 bg-primary hover:bg-primary/90 text-primary-foreground px-4 py-2.5 rounded-lg text-sm font-medium"
                  >
                    <Plus className="h-4 w-4" aria-hidden="true" /> {tq("saveCurrent")}
                  </button>
                </div>

                {savedLoading && (
                  <div className="flex justify-center py-8"><Loader2 className="h-6 w-6 animate-spin text-primary" /></div>
                )}

                {/* Grid */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {savedQueries.filter(sq =>
                    !savedSearch || sq.name.toLowerCase().includes(savedSearch.toLowerCase()) ||
                    sq.tags.some(tag => tag.toLowerCase().includes(savedSearch.toLowerCase()))
                  ).map((sq) => (
                    <div key={sq.id} className="border-b py-3">
                      <div className="flex items-start justify-between mb-2">
                        <div className="cursor-pointer flex-1" onClick={() => loadDSLIntoBuilder(sq.query_dsl)}>
                          <h3 className="text-sm font-semibold text-foreground hover:text-primary transition-colors">{sq.name}</h3>
                          {sq.description && <p className="text-xs text-muted-foreground mt-0.5">{sq.description}</p>}
                        </div>
                        <button onClick={() => togglePublic(sq)} className="text-muted-foreground hover:text-foreground ml-2" title={sq.is_public ? tq("public") : tq("private")}>
                          {sq.is_public ? <Eye className="h-4 w-4" /> : <EyeOff className="h-4 w-4" />}
                        </button>
                      </div>
                      <div className="flex flex-wrap gap-1.5 mb-3">
                        {sq.category && <span className="bg-primary/10 text-primary px-2 py-0.5 rounded text-xs">{sq.category}</span>}
                        {sq.tags.map(tag => <span key={tag} className="text-xs text-muted-foreground">#{tag}</span>)}
                      </div>
                      <div className="flex items-center gap-4 text-[10px] text-muted-foreground/70 mb-3">
                        <span>{tq("saved.runs", { count: sq.run_count })}</span>
                        <span>{tq("saved.avg", { ms: sq.avg_runtime_ms })}</span>
                        {sq.last_run && <span>{tq("last", { time: formatTime(sq.last_run) })}</span>}
                      </div>
                      <div className="flex gap-2">
                        <button onClick={() => runSaved(sq)} className="flex items-center gap-1 bg-primary hover:bg-primary/90 text-primary-foreground px-3 py-1.5 rounded text-xs font-medium">
                          <Play className="h-3 w-3" aria-hidden="true" /> {tq("run")}
                        </button>
                        <button onClick={() => setEditingSaved(sq)} className="flex items-center gap-1 bg-muted hover:bg-muted text-foreground px-3 py-1.5 rounded text-xs">
                          <Pencil className="h-3 w-3" aria-hidden="true" /> {t("common.edit")}
                        </button>
                        <button onClick={() => duplicateSaved(sq.id)} className="flex items-center gap-1 bg-muted hover:bg-muted text-foreground px-3 py-1.5 rounded text-xs">
                          <Copy className="h-3 w-3" aria-hidden="true" /> {tq("duplicate")}
                        </button>
                        <button onClick={() => deleteSaved(sq.id)} className="flex items-center gap-1 bg-muted hover:bg-red-900/50 text-muted-foreground hover:text-red-400 px-3 py-1.5 rounded text-xs">
                          <Trash2 className="h-3 w-3" aria-hidden="true" /> {t("common.delete")}
                        </button>
                      </div>
                    </div>
                  ))}
                </div>

                {/* Edit modal */}
                {editingSaved && (
                  <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50" onClick={() => setEditingSaved(null)}>
                    <div className="bg-card border border-border rounded-lg p-6 w-full max-w-md space-y-3" onClick={e => e.stopPropagation()}>
                      <h3 className="text-sm font-semibold text-foreground">{tq("saved.edit")}</h3>
                      <input type="text" value={editingSaved.name} onChange={e => setEditingSaved({ ...editingSaved, name: e.target.value })} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground" />
                      <input type="text" value={editingSaved.description} onChange={e => setEditingSaved({ ...editingSaved, description: e.target.value })} placeholder={tq("descriptionField")} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground" />
                      <input type="text" value={editingSaved.category} onChange={e => setEditingSaved({ ...editingSaved, category: e.target.value })} placeholder={tq("category")} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground" />
                      <div className="flex gap-2">
                        <button onClick={() => updateSavedQuery(editingSaved)} className="bg-primary hover:bg-primary/90 text-primary-foreground px-4 py-2 rounded text-sm">{t("common.save")}</button>
                        <button onClick={() => setEditingSaved(null)} className="bg-muted hover:bg-muted text-foreground px-4 py-2 rounded text-sm">{t("common.cancel")}</button>
                      </div>
                    </div>
                  </div>
                )}

                {/* Run result slide-out */}
                {savedRunResult && (
                  <div className="fixed inset-y-0 right-0 w-[600px] bg-card border-l border-border shadow-2xl z-50 overflow-y-auto">
                    <div className="p-4 border-b border-border flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        <CheckCircle2 className="h-4 w-4 text-green-400" />
                        <span className="text-sm text-foreground">{tq("rowsIn", { count: savedRunResult.result.rowCount, ms: savedRunResult.result.executionMs })}</span>
                      </div>
                      <button onClick={() => setSavedRunResult(null)} className="text-muted-foreground hover:text-foreground"><X className="h-5 w-5" /></button>
                    </div>
                    <div className="overflow-x-auto">
                      <table className="w-full text-xs">
                        <thead className="bg-muted/50 sticky top-0">
                          <tr>{savedRunResult.result.columns.map(c => <th key={c} className="px-3 py-2 text-left text-muted-foreground font-medium">{c}</th>)}</tr>
                        </thead>
                        <tbody className="divide-y divide-border/30">
                          {savedRunResult.result.rows.map((r, i) => (
                            <tr key={i} className="hover:bg-muted/20">
                              {savedRunResult.result.columns.map(c => (
                                <td key={c} className="px-3 py-1.5 text-muted-foreground font-mono truncate max-w-[200px]">{String(r[c] ?? "-")}</td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </div>
            )}

            {/* ─── Schedules Tab ───────────────────────────────── */}
            {activeTab === "schedules" && (
              <div className="space-y-4">
                <div className="flex justify-between items-center">
                  <h2 className="text-lg font-semibold text-foreground flex items-center gap-2">
                    <Calendar className="h-4 w-4 text-muted-foreground" aria-hidden="true" /> {tq("schedules.title")}
                  </h2>
                  <button onClick={() => setShowScheduleForm(!showScheduleForm)} className="flex items-center gap-2 bg-primary hover:bg-primary/90 text-primary-foreground px-4 py-2.5 rounded-lg text-sm font-medium">
                    <Plus className="h-4 w-4" aria-hidden="true" /> {tq("schedules.create")}
                  </button>
                </div>

                {showScheduleForm && (
                  <div className="space-y-3 border-t border-foreground/25 pt-4">
                    <h3 className="text-sm font-semibold text-foreground">{tq("schedules.create")}</h3>
                    <input type="text" placeholder={tq("schedules.name")} value={scheduleForm.name} onChange={e => setScheduleForm({ ...scheduleForm, name: e.target.value })} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground" />
                    <select value={scheduleForm.saved_query_id} onChange={e => setScheduleForm({ ...scheduleForm, saved_query_id: e.target.value })} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground">
                      <option value="">{tq("chooseSaved")}</option>
                      {savedQueries.map(sq => <option key={sq.id} value={sq.id}>{sq.name}</option>)}
                    </select>
                    <div className="grid grid-cols-2 gap-3">
                      <div>
                        <label className="text-xs text-muted-foreground mb-1 block">{tq("schedules.when")}</label>
                        <select value={scheduleForm.cron_expression} onChange={e => setScheduleForm({ ...scheduleForm, cron_expression: e.target.value })} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground">
                          {CRON_PRESETS.map((p, i) => <option key={p.value} value={p.value}>{tq(`cron.${i}`)}</option>)}
                        </select>
                      </div>
                      <div>
                        <label className="text-xs text-muted-foreground mb-1 block">{tq("schedules.format")}</label>
                        <select value={scheduleForm.output_format} onChange={e => setScheduleForm({ ...scheduleForm, output_format: e.target.value })} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground">
                          <option value="JSON">JSON</option>{/* i18n-ignore: file format name */}
                          <option value="CSV">CSV</option>{/* i18n-ignore: file format name */}
                          <option value="Email">{tq("schedules.email")}</option>
                        </select>
                      </div>
                    </div>
                    <div className="flex gap-2">
                      <button onClick={createSchedule} disabled={!scheduleForm.name || !scheduleForm.saved_query_id} className="bg-primary hover:bg-primary/90 disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted text-primary-foreground px-4 py-2 rounded-lg text-sm font-medium">{t("common.create")}</button>
                      <button onClick={() => setShowScheduleForm(false)} className="bg-muted hover:bg-muted text-foreground px-4 py-2 rounded-lg text-sm">{t("common.cancel")}</button>
                    </div>
                  </div>
                )}

                {schedulesLoading && <div className="flex justify-center py-8"><Loader2 className="h-6 w-6 animate-spin text-primary" /></div>}

                <div className="overflow-hidden border-t border-foreground/25">
                  {schedules.length === 0 && !schedulesLoading ? (
                    <p className="py-2 text-sm text-muted-foreground">{tq("schedules.empty")}</p>
                  ) : (
                    <div className="divide-y divide-border/50">
                      {schedules.map(s => (
                        <div key={s.id}>
                          <div className="px-4 py-3 flex items-center gap-4">
                            <button onClick={() => toggleSchedule(s)} className="flex-shrink-0">
                              {s.enabled ? <ToggleRight className="h-5 w-5 text-primary" /> : <ToggleLeft className="h-5 w-5 text-muted-foreground/70" />}
                            </button>
                            <div className="flex-1 min-w-0">
                              <div className="flex items-center gap-2">
                                <span className="text-sm font-medium text-foreground">{s.name}</span>
                                {s.saved_query_name && <span className="text-xs text-muted-foreground/70">→ {s.saved_query_name}</span>}
                              </div>
                              <div className="flex items-center gap-4 text-[10px] text-muted-foreground/70 mt-0.5">
                                <span className="inline-flex items-center gap-1"><Clock className="h-3 w-3" aria-hidden="true" />{cronLabel(s.cron_expression)}</span>
                                <span>{tq("schedules.formatValue", { format: s.output_format || "JSON" })}</span>
                                {s.next_run && <span>{tq("next", { time: formatTime(s.next_run) })}</span>}
                                {s.last_run && <span>{tq("last", { time: formatTime(s.last_run) })}</span>}
                              </div>
                            </div>
                            <span className={`px-2 py-0.5 rounded text-xs ${
                              s.status === "active" || s.status === "success" ? "bg-green-500/20 text-green-400" :
                              s.status === "error" ? "bg-red-500/20 text-red-400" :
                              "bg-zinc-500/20 text-muted-foreground"
                            }`}>{s.status}</span>
                            <div className="flex gap-1">
                              <button onClick={() => runScheduleNow(s.id)} className="text-xs text-primary hover:underline px-2 py-1">{tq("schedules.runNow")}</button>
                              <button onClick={() => {
                                if (expandedSchedule === s.id) { setExpandedSchedule(null); }
                                else { setExpandedSchedule(s.id); fetchScheduleResults(s.id); }
                              }} className="text-xs text-muted-foreground hover:text-foreground px-2 py-1 rounded bg-muted hover:bg-muted">
                                {expandedSchedule === s.id ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
                              </button>
                              <button onClick={() => deleteSchedule(s.id)} className="text-xs text-muted-foreground hover:text-red-400 px-2 py-1 rounded bg-muted hover:bg-muted">
                                <Trash2 className="h-3 w-3" />
                              </button>
                            </div>
                          </div>
                          {expandedSchedule === s.id && (
                            <div className="px-4 pb-3 pl-12">
                              <h4 className="text-xs text-muted-foreground mb-2">{tq("schedules.recent")}</h4>
                              {(scheduleResults[s.id] || []).length === 0 ? (
                                <span className="text-xs text-muted-foreground">{tq("schedules.noResults")}</span>
                              ) : (
                                <div className="space-y-1">
                                  {(scheduleResults[s.id] || []).slice(0, 5).map(r => (
                                    <div key={r.id} className="flex items-center gap-4 text-xs">
                                      <span className={`px-1.5 py-0.5 rounded ${r.status === "success" ? "bg-green-500/20 text-green-400" : "bg-red-500/20 text-red-400"}`}>{r.status}</span>
                                      <span className="text-muted-foreground">{tq("rows", { count: r.row_count })}</span>
                                      <span className="text-muted-foreground">{r.runtime_ms}ms</span>
                                      <span className="text-muted-foreground/70">{formatTime(r.ran_at)}</span>
                                    </div>
                                  ))}
                                </div>
                              )}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* ─── Dashboards Tab ──────────────────────────────── */}
            {activeTab === "dashboards" && (
              <div className="space-y-4">
                {/* Top bar */}
                <div className="flex gap-3 items-center">
                  <select
                    value={selectedDashboard?.id || ""}
                    onChange={(e) => { if (e.target.value) loadDashboard(e.target.value); else setSelectedDashboard(null); }}
                    className="flex-1 rounded-md border bg-background px-3 py-2 text-sm"
                  >
                    <option value="">{tq("dash.choose")}</option>
                    {dashboards.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
                  </select>
                  <button onClick={() => setShowDashboardForm(!showDashboardForm)} className="flex items-center gap-2 bg-primary hover:bg-primary/90 text-primary-foreground px-4 py-2.5 rounded-lg text-sm font-medium">
                    <Plus className="h-4 w-4" aria-hidden="true" /> {tq("dash.new")}
                  </button>
                </div>

                {showDashboardForm && (
                  <div className="space-y-3 border-t border-foreground/25 pt-4">
                    <h3 className="text-sm font-semibold text-foreground">{tq("dash.new")}</h3>
                    <input type="text" placeholder={tq("dash.name")} value={dashboardForm.name} onChange={e => setDashboardForm({ ...dashboardForm, name: e.target.value })} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground" />
                    <input type="text" placeholder={tq("descriptionField")} value={dashboardForm.description} onChange={e => setDashboardForm({ ...dashboardForm, description: e.target.value })} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground" />
                    <div className="flex gap-2">
                      <button onClick={createDashboard} disabled={!dashboardForm.name} className="bg-primary hover:bg-primary/90 disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted text-primary-foreground px-4 py-2 rounded-lg text-sm font-medium">{t("common.create")}</button>
                      <button onClick={() => setShowDashboardForm(false)} className="bg-muted hover:bg-muted text-foreground px-4 py-2 rounded-lg text-sm">{t("common.cancel")}</button>
                    </div>
                  </div>
                )}

                {dashboardsLoading && <div className="flex justify-center py-8"><Loader2 className="h-6 w-6 animate-spin text-primary" /></div>}

                {/* Dashboard view */}
                {selectedDashboard && (
                  <div className="space-y-4">
                    {/* Dashboard header */}
                    <div className="border-t border-foreground/25 pt-4">
                      <div className="flex items-center justify-between">
                        {editingDashboard ? (
                          <div className="flex-1 space-y-2 mr-4">
                            <input type="text" value={selectedDashboard.name} onChange={e => setSelectedDashboard({ ...selectedDashboard, name: e.target.value })} className="w-full bg-background border rounded-md px-3 py-1.5 text-sm text-foreground" />
                            <input type="text" value={selectedDashboard.description} onChange={e => setSelectedDashboard({ ...selectedDashboard, description: e.target.value })} placeholder={tq("descriptionField")} className="w-full bg-background border rounded-md px-3 py-1.5 text-sm text-foreground" />
                            <div className="flex gap-2">
                              <button onClick={updateDashboard} className="bg-primary hover:bg-primary/90 text-primary-foreground px-3 py-1.5 rounded text-xs">{t("common.save")}</button>
                              <button onClick={() => setEditingDashboard(false)} className="bg-muted hover:bg-muted text-foreground px-3 py-1.5 rounded text-xs">{t("common.cancel")}</button>
                            </div>
                          </div>
                        ) : (
                          <div>
                            <h2 className="text-lg font-semibold text-foreground">{selectedDashboard.name}</h2>
                            {selectedDashboard.description && <p className="text-xs text-muted-foreground mt-0.5">{selectedDashboard.description}</p>}
                          </div>
                        )}
                        <div className="flex gap-2">
                          <button onClick={() => setShowWidgetForm(!showWidgetForm)} className="flex items-center gap-1 bg-primary hover:bg-primary/90 text-primary-foreground px-3 py-1.5 rounded text-xs font-medium">
                            <Plus className="h-3 w-3" aria-hidden="true" /> {tq("dash.addWidget")}
                          </button>
                          <button onClick={() => setEditingDashboard(true)} className="text-muted-foreground hover:text-foreground"><Pencil className="h-4 w-4" /></button>
                          <button onClick={() => deleteDashboard(selectedDashboard.id)} className="text-muted-foreground hover:text-red-400"><Trash2 className="h-4 w-4" /></button>
                        </div>
                      </div>
                    </div>

                    {/* Add widget form */}
                    {showWidgetForm && (
                      <div className="space-y-3 border-t border-foreground/25 pt-4">
                        <h3 className="text-sm font-semibold text-foreground">{tq("dash.addWidget")}</h3>
                        <input type="text" placeholder={tq("dash.widgetTitle")} value={widgetForm.title} onChange={e => setWidgetForm({ ...widgetForm, title: e.target.value })} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground" />
                        <select value={widgetForm.saved_query_id} onChange={e => setWidgetForm({ ...widgetForm, saved_query_id: e.target.value })} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground">
                          <option value="">{tq("chooseSaved")}</option>
                          {savedQueries.map(sq => <option key={sq.id} value={sq.id}>{sq.name}</option>)}
                        </select>
                        <div className="grid grid-cols-2 gap-3">
                          <select value={widgetForm.visualization} onChange={e => setWidgetForm({ ...widgetForm, visualization: e.target.value })} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground">
                            <option value="table">{tq("viz.table")}</option>
                            <option value="number">{tq("viz.number")}</option>
                            <option value="bar">{tq("viz.bar")}</option>
                            <option value="list">{tq("viz.list")}</option>
                            <option value="pie">{tq("viz.pie")} {tq("soon")}</option>
                            <option value="line">{tq("viz.line")} {tq("soon")}</option>
                          </select>
                          <input type="number" placeholder={tq("dash.position")} value={widgetForm.position} onChange={e => setWidgetForm({ ...widgetForm, position: parseInt(e.target.value) || 0 })} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground" />
                        </div>
                        <div className="flex gap-2">
                          <button onClick={addWidget} disabled={!widgetForm.title || !widgetForm.saved_query_id} className="bg-primary hover:bg-primary/90 disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted text-primary-foreground px-4 py-2 rounded-lg text-sm font-medium">{tq("add")}</button>
                          <button onClick={() => setShowWidgetForm(false)} className="bg-muted hover:bg-muted text-foreground px-4 py-2 rounded-lg text-sm">{t("common.cancel")}</button>
                        </div>
                      </div>
                    )}

                    {/* Widget grid */}
                    {selectedDashboard.widgets.length === 0 ? (
                      <div className="py-2 text-sm text-muted-foreground">
                        {tq("dash.noWidgets")}
                      </div>
                    ) : (
                      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                        {selectedDashboard.widgets.sort((a, b) => a.position - b.position).map(w => (
                          <div key={w.id} className="overflow-hidden border-t border-foreground/25">
                            <div className="px-3 py-2 border-b border-border flex items-center justify-between">
                              <div className="flex items-center gap-2 text-sm font-medium text-foreground">
                                {vizIcon(w.visualization)}
                                {editingWidget?.id === w.id ? (
                                  <input type="text" value={editingWidget.title} onChange={e => setEditingWidget({ ...editingWidget, title: e.target.value })} className="bg-background border rounded-md px-2 py-0.5 text-xs text-foreground w-32" />
                                ) : w.title}
                              </div>
                              <div className="flex gap-1">
                                {editingWidget?.id === w.id ? (
                                  <>
                                    <select value={editingWidget.visualization} onChange={e => setEditingWidget({ ...editingWidget, visualization: e.target.value })} className="bg-background border rounded-md px-1 py-0.5 text-[10px] text-foreground">
                                      <option value="table">{tq("viz.table")}</option><option value="number">{tq("viz.number")}</option><option value="bar">{tq("viz.bar")}</option><option value="list">{tq("viz.list")}</option><option value="pie">{tq("viz.pie")}</option><option value="line">{tq("viz.line")}</option>
                                    </select>
                                    <button onClick={() => updateWidget(editingWidget)} className="text-green-400 hover:text-green-300"><CheckCircle2 className="h-3.5 w-3.5" /></button>
                                    <button onClick={() => setEditingWidget(null)} className="text-muted-foreground hover:text-foreground"><X className="h-3.5 w-3.5" /></button>
                                  </>
                                ) : (
                                  <>
                                    <button onClick={() => setEditingWidget(w)} className="text-muted-foreground/70 hover:text-foreground"><Pencil className="h-3 w-3" /></button>
                                    <button onClick={() => removeWidget(w.id)} className="text-muted-foreground/70 hover:text-red-400"><Trash2 className="h-3 w-3" /></button>
                                  </>
                                )}
                              </div>
                            </div>
                            <div className="p-3">
                              {renderWidgetContent(w)}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {!selectedDashboard && !showDashboardForm && dashboards.length > 0 && (
                  <div className="py-2 text-sm text-muted-foreground">
                    {tq("dash.pick")}
                  </div>
                )}

                {!selectedDashboard && !showDashboardForm && dashboards.length === 0 && !dashboardsLoading && (
                  <div className="py-2 text-sm text-muted-foreground">
                    {tq("dash.none")}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </StandardPage>
  );
}
