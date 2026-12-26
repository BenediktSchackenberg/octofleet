"use client";

import { useState } from "react";
import { useQuerySchema } from "./useQuerySchema";
import { useQueryExecution } from "./useQueryExecution";
import { useTabParam } from "./useTabParam";
import { clearUrlFilters } from "@/components/query/use-url-filters";
import { readQuery, type QueryDSL, type SavedQuery } from "@/lib/query-api";

// ─── Types (re-exported for consumers) ───────────────────────────────

export interface SchemaTable {
  name: string;
  description: string;
  columns: SchemaColumn[];
  joins?: string[];
}

export interface SchemaColumn {
  name: string;
  type: string;
  description: string;
}

export interface SchemaCategory {
  name: string;
  icon: string;
  tables: SchemaTable[];
}

export interface QueryTemplate {
  id: string;
  name: string;
  description: string;
  category: string;
  query: QueryDSL;
}

export interface LiveResult {
  nodeId: string;
  hostname: string;
  data: Record<string, unknown>[];
  error?: string;
}

// ─── Helpers ─────────────────────────────────────────────────────────

export const OP_LABELS: Record<string, string> = {
  "=": "equals",
  "!=": "not equals",
  ">": "greater than",
  "<": "less than",
  ">=": "≥",
  "<=": "≤",
  ilike: "contains",
  in: "in list",
  not_in: "not in list",
  is_null: "is empty",
  is_not_null: "is not empty",
};

export const TABS = ["builder", "live", "templates", "history", "saved", "schedules", "dashboards"] as const;
export type TabId = (typeof TABS)[number];

// ─── Orchestrator Hook ───────────────────────────────────────────────

export function useQueryEngine() {
  const [activeTab, selectTab] = useTabParam<TabId>("builder", TABS);
  // the saved query that is open in the builder, to save changes to it
  const [openedSaved, setOpenedSaved] = useState<{ id: string; name: string } | null>(null);

  const schemaHook = useQuerySchema();
  const execHook = useQueryExecution(schemaHook.getTableColumns);

  /** Each tab has its own filters in the URL */
  const setActiveTab = (tab: string) => {
    clearUrlFilters();
    selectTab(tab);
  };

  const openQuery = (query: QueryDSL, saved: SavedQuery | null = null) => {
    execHook.loadDSLIntoBuilder(query);
    // the builder shows one more table and one sort order: a query with more must not be overwritten with less
    const complete = (query.joins?.length ?? 0) <= 1 && (query.orderBy?.length ?? 0) <= 1 && !query.offset;
    setOpenedSaved(saved && complete ? { id: saved.id, name: saved.name } : null);
    setActiveTab("builder");
  };
  const loadTemplate = (t: QueryTemplate) => openQuery(readQuery(t.query));

  return {
    // Schema
    schema: schemaHook.schema,
    templates: schemaHook.templates,
    expandedCat: schemaHook.expandedCat, setExpandedCat: schemaHook.setExpandedCat,
    expandedTable: schemaHook.expandedTable, setExpandedTable: schemaHook.setExpandedTable,
    stats: schemaHook.stats, loadStats: schemaHook.loadStats,
    // Query builder
    selectedTable: execHook.selectedTable, setSelectedTable: execHook.setSelectedTable,
    selectedJoin: execHook.selectedJoin, setSelectedJoin: execHook.setSelectedJoin,
    selectedColumns: execHook.selectedColumns, setSelectedColumns: execHook.setSelectedColumns,
    whereClauses: execHook.whereClauses, setWhereClauses: execHook.setWhereClauses,
    orderBy: execHook.orderBy, setOrderBy: execHook.setOrderBy,
    orderDir: execHook.orderDir, setOrderDir: execHook.setOrderDir,
    limit: execHook.limit, setLimit: execHook.setLimit,
    groupBy: execHook.groupBy, setGroupBy: execHook.setGroupBy,
    // Results
    result: execHook.result, loading: execHook.loading,
    error: execHook.error, setError: execHook.setError,
    // Live query
    liveMode: execHook.liveMode, setLiveMode: execHook.setLiveMode,
    liveCommand: execHook.liveCommand, setLiveCommand: execHook.setLiveCommand,
    liveResults: execHook.liveResults, liveRunning: execHook.liveRunning,
    executeLiveQuery: execHook.executeLiveQuery,
    // Tab
    activeTab, setActiveTab,
    // Columns
    tableColumns: execHook.tableColumns, joinTableColumns: execHook.joinTableColumns,
    allColumns: execHook.allColumns,
    // Actions
    buildCurrentDSL: execHook.buildCurrentDSL, executeQuery: execHook.executeQuery,
    loadTemplate, openQuery, openedSaved, setOpenedSaved,
    addWhere: execHook.addWhere, removeWhere: execHook.removeWhere,
    updateWhere: execHook.updateWhere,
    exportCsv: execHook.exportCsv, copyJson: execHook.copyJson,
  };
}
