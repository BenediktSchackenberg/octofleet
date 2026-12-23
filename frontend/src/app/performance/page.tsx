"use client";

import Link from "next/link";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Checkbox } from "@/components/ui/checkbox";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetDescription } from "@/components/ui/sheet";
import { 
  RefreshCw, Cpu, MemoryStick, HardDrive, Activity, X, Star, StarOff,
  ChevronDown, ChevronRight, Clock, AlertTriangle, CheckCircle, XCircle, Eye, EyeOff,
  Terminal, RotateCcw, ExternalLink, Server, Monitor
} from "lucide-react";
import { AreaChart, Area, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid } from "recharts";
import { chartTooltip } from "@/lib/chart-theme";
import {
  usePerformanceDashboard,
  getWorstMetric, getNodeStatus, getHeatIntensity, secondsAgo,
  TIME_RANGES, AUTO_REFRESH_OPTIONS, NO_GROUP_KEY, PINNED_GROUP_KEY,
  type NodeMetrics, type NodeTimeseries, type GroupByMode, type SortMode, type StatusFilter, type TimeRange,
} from "@/hooks/usePerformanceDashboard";
import { formatNumber, formatTime } from "@/lib/format";
import { SearchInput } from "@/components/ui/search-input";
import { useI18n } from "@/lib/i18n-context";
import { BusyButton } from "@/components/ui/busy-button";

// ============== Components ==============

type Metric = "cpu" | "ram" | "disk";

/** CPU, RAM, disk in the selected language. */
function useMetricLabel() {
  const { t } = useI18n();
  return (metric: Metric) => t(`performancePage.metric.${metric}`);
}

// Heat Cell Component
function HeatCell({ value, metric }: { value: number | null; metric: Metric }) {
  const intensity = getHeatIntensity(value);
  const colors: Record<string, Record<number, string>> = {
    cpu: { 0: "bg-muted", 1: "bg-blue-200", 2: "bg-blue-400", 3: "bg-blue-600", 4: "bg-blue-800" },
    ram: { 0: "bg-muted", 1: "bg-green-200", 2: "bg-green-400", 3: "bg-green-600", 4: "bg-green-800" },
    disk: { 0: "bg-muted", 1: "bg-purple-200", 2: "bg-purple-400", 3: "bg-purple-600", 4: "bg-purple-800" },
  };
  
  const bars = [1, 2, 3, 4];
  
  return (
    <div className="flex items-center gap-1">
      <div className="flex gap-0.5">
        {bars.map((i) => (
          <div 
            key={i} 
            className={`w-2 h-4 rounded-sm ${i <= intensity ? colors[metric][intensity] : "bg-muted"}`} 
          />
        ))}
      </div>
      <span className={`text-xs font-mono w-8 ${intensity >= 4 ? "text-red-400 font-bold" : intensity >= 3 ? "text-yellow-600" : ""}`}>
        {value !== null ? Math.round(value) : "-"}
      </span>
      {intensity >= 4 && <AlertTriangle className="h-3 w-3 text-red-400" />}
      {intensity === 3 && <AlertTriangle className="h-3 w-3 text-yellow-600" />}
    </div>
  );
}

// Status Badge Component
function StatusBadge({ status }: { status: "crit" | "warn" | "ok" | "offline" | "stale" }) {
  const { t } = useI18n();
  const config: Record<typeof status, { className: string; icon: React.ReactNode }> = {
    crit: { className: "bg-red-600 text-white", icon: <XCircle className="h-3 w-3" /> },
    warn: { className: "bg-yellow-500 text-black", icon: <AlertTriangle className="h-3 w-3" /> },
    ok: { className: "bg-green-600 text-white", icon: <CheckCircle className="h-3 w-3" /> },
    offline: { className: "bg-muted/500 text-white", icon: <XCircle className="h-3 w-3" /> },
    stale: { className: "bg-zinc-500 text-white", icon: <Clock className="h-3 w-3" /> },
  };
  const c = config[status];
  return (
    <Badge className={`${c.className} gap-1 text-xs px-1.5 py-0`}>
      {c.icon}
      {t(`performancePage.status.${status}`)}
    </Badge>
  );
}

// Hotspot Matrix Row
function HotspotRow({ 
  node, 
  isSelected, 
  isPinned,
  onSelect, 
  onPin 
}: { 
  node: NodeMetrics; 
  isSelected: boolean;
  isPinned: boolean;
  onSelect: (nodeId: string, multi: boolean) => void;
  onPin: (nodeId: string) => void;
}) {
  const metricLabel = useMetricLabel();
  const worst = getWorstMetric(node);
  const status = getNodeStatus(node);
  
  return (
    <div 
      className={`grid grid-cols-[24px_1fr_80px_80px_80px_60px_50px] gap-2 items-center py-1.5 px-2 text-sm cursor-pointer hover:bg-muted/50 border-b border-muted/30 ${isSelected ? "bg-primary/10" : ""}`}
      onClick={(e) => onSelect(node.nodeId, e.shiftKey)}
    >
      <button 
        onClick={(e) => { e.stopPropagation(); onPin(node.nodeId); }}
        className="hover:text-yellow-500"
      >
        {isPinned ? <Star className="h-4 w-4 text-yellow-500 fill-yellow-500" /> : <StarOff className="h-4 w-4 text-muted-foreground" />}
      </button>
      <div className="flex items-center gap-2 truncate">
        <Monitor className="h-4 w-4 text-muted-foreground shrink-0" />
        <span className="font-medium truncate">{node.hostname}</span>
        {status !== "ok" && status !== "offline" && <StatusBadge status={status} />}
      </div>
      <HeatCell value={node.cpu.avg} metric="cpu" />
      <HeatCell value={node.ram.avg} metric="ram" />
      <HeatCell value={node.disk.avg} metric="disk" />
      <Badge variant="outline" className="text-xs justify-center">
        {metricLabel(worst.metric)}
      </Badge>
      <span className={`text-xs font-mono ${status === "stale" ? "text-yellow-600" : "text-muted-foreground"}`}>
        {secondsAgo(node.lastSeen)}
      </span>
    </div>
  );
}

// Grouped Node List Row
function NodeListRow({ 
  node, 
  isSelected,
  onSelect 
}: { 
  node: NodeMetrics; 
  isSelected: boolean;
  onSelect: (nodeId: string) => void;
}) {
  const metricLabel = useMetricLabel();
  const worst = getWorstMetric(node);
  const status = getNodeStatus(node);
  
  const ProgressBar = ({ value, color }: { value: number | null; color: string }) => {
    const pct = Math.min(value ?? 0, 100);
    const bgColor = pct > 90 ? "bg-red-500" : pct > 75 ? "bg-yellow-500" : color;
    return (
      <div className="flex items-center gap-2">
        <div className="w-20 h-2.5 bg-muted rounded-full overflow-hidden">
          <div className={`h-full ${bgColor}`} style={{ width: `${pct}%` }} />
        </div>
        <span className={`text-xs font-mono w-10 ${pct > 90 ? "text-red-400 font-bold" : pct > 75 ? "text-yellow-600" : ""}`}>
          {value !== null ? `${Math.round(value)}%` : "-"}
        </span>
      </div>
    );
  };
  
  return (
    <div 
      className={`grid grid-cols-[80px_1fr_140px_140px_140px_60px] gap-3 items-center py-2 px-3 cursor-pointer hover:bg-muted/50 border-b ${isSelected ? "bg-primary/10" : ""}`}
      onClick={() => onSelect(node.nodeId)}
    >
      <StatusBadge status={status} />
      <div className="flex items-center gap-2 truncate">
        <span className="font-medium">{node.hostname}</span>
        {node.tags && node.tags.length > 0 && (
          <div className="flex gap-1">
            {node.tags.slice(0, 2).map(t => (
              <Badge key={t} variant="secondary" className="text-xs px-1">{t}</Badge>
            ))}
          </div>
        )}
      </div>
      <ProgressBar value={node.cpu.avg} color="bg-blue-500" />
      <ProgressBar value={node.ram.avg} color="bg-green-500" />
      <ProgressBar value={node.disk.avg} color="bg-purple-500" />
      <Badge variant="outline" className="text-xs justify-center">{metricLabel(worst.metric)}</Badge>
    </div>
  );
}

// Node Details Drawer
function NodeDetailsDrawer({ 
  node, 
  timeseries,
  onClose 
}: { 
  node: NodeMetrics | null;
  timeseries: NodeTimeseries | null;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const metricLabel = useMetricLabel();
  if (!node) return null;
  
  const status = getNodeStatus(node);
  const worst = getWorstMetric(node);
  
  return (
    <Sheet open={!!node} onOpenChange={() => onClose()}>
      <SheetContent className="w-[450px] sm:w-[540px] overflow-y-auto">
        <SheetHeader>
          <SheetTitle className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Server className="h-5 w-5" />
              {node.hostname}
              <StatusBadge status={status} />
            </div>
          </SheetTitle>
          <SheetDescription className="sr-only">{t("performancePage.drawerDescription")}</SheetDescription>
        </SheetHeader>
        
        <div className="mt-6 space-y-6">
          {/* Tags */}
          {node.tags && node.tags.length > 0 && (
            <div className="flex flex-wrap gap-1">
              {node.tags.map(t => (
                <Badge key={t} variant="secondary">{t}</Badge>
              ))}
            </div>
          )}
          
          {/* Current Metrics */}
          <div className="grid grid-cols-3 gap-4">
            <Card className={node.cpu.avg && node.cpu.avg > 85 ? "border-red-500" : ""}>
              <CardHeader className="pb-1 pt-3 px-3">
                <CardDescription className="text-xs">{metricLabel("cpu")}</CardDescription>
                <CardTitle className="text-2xl text-blue-500">
                  {node.cpu.avg?.toFixed(0) ?? "-"}%
                </CardTitle>
              </CardHeader>
            </Card>
            <Card className={node.ram.avg && node.ram.avg > 85 ? "border-red-500" : ""}>
              <CardHeader className="pb-1 pt-3 px-3">
                <CardDescription className="text-xs">{metricLabel("ram")}</CardDescription>
                <CardTitle className={`text-2xl ${worst.metric === "ram" ? "text-red-500" : "text-green-500"}`}>
                  {node.ram.avg?.toFixed(0) ?? "-"}%
                </CardTitle>
              </CardHeader>
            </Card>
            <Card className={node.disk.avg && node.disk.avg > 85 ? "border-red-500" : ""}>
              <CardHeader className="pb-1 pt-3 px-3">
                <CardDescription className="text-xs">{metricLabel("disk")}</CardDescription>
                <CardTitle className={`text-2xl ${worst.metric === "disk" ? "text-red-500" : "text-purple-500"}`}>
                  {node.disk.avg?.toFixed(0) ?? "-"}%
                </CardTitle>
              </CardHeader>
            </Card>
          </div>
          
          {/* Worst Metric Highlight */}
          <div className="p-3 bg-muted rounded-lg">
            <div className="text-sm text-muted-foreground">{t("performancePage.worstMetric")}</div>
            <div className="text-lg font-bold">{t("performancePage.worstValue", { metric: metricLabel(worst.metric), value: formatNumber(worst.value, { maximumFractionDigits: 1, minimumFractionDigits: 1 }) })}</div>
          </div>
          
          {/* Trend Chart */}
          {timeseries && timeseries.timeseries && timeseries.timeseries.length > 0 && (
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">{t("performancePage.trend")}</CardTitle>
              </CardHeader>
              <CardContent>
                <div className="h-[150px]">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={timeseries.timeseries} margin={{ top: 5, right: 5, left: -20, bottom: 5 }}>
                      <CartesianGrid strokeDasharray="3 3" className="stroke-muted" />
                      <XAxis dataKey="time" tickFormatter={(t) => formatTime(t, { hour: "2-digit", minute: "2-digit" })} tick={{ fontSize: 9 }} />
                      <YAxis domain={[0, 100]} tick={{ fontSize: 9 }} />
                      <Tooltip {...chartTooltip} />
                      <Area type="monotone" dataKey="cpu" name={metricLabel("cpu")} stroke="#3b82f6" fill="#3b82f6" fillOpacity={0.2} strokeWidth={1.5} />
                      <Area type="monotone" dataKey="ram" name={metricLabel("ram")} stroke="#22c55e" fill="#22c55e" fillOpacity={0.2} strokeWidth={1.5} />
                      <Area type="monotone" dataKey="disk" name={metricLabel("disk")} stroke="#a855f7" fill="#a855f7" fillOpacity={0.2} strokeWidth={1.5} />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
                <div className="flex justify-center gap-4 mt-2 text-xs">
                  <span className="flex items-center gap-1"><div className="w-3 h-3 bg-blue-500 rounded" /> {metricLabel("cpu")}</span>
                  <span className="flex items-center gap-1"><div className="w-3 h-3 bg-green-500 rounded" /> {metricLabel("ram")}</span>
                  <span className="flex items-center gap-1"><div className="w-3 h-3 bg-purple-500 rounded" /> {metricLabel("disk")}</span>
                </div>
              </CardContent>
            </Card>
          )}
          
          {/* Info */}
          <div className="space-y-2 text-sm">
            <div className="flex justify-between">
              <span className="text-muted-foreground">{t("performancePage.os")}</span>
              <span>{node.osName || "-"}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">{t("performancePage.lastSeen")}</span>
              <span>{node.lastSeen ? t("performancePage.ago", { time: secondsAgo(node.lastSeen) }) : "-"}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">{t("performancePage.dataPoints")}</span>
              <span>{node.dataPoints}</span>
            </div>
          </div>
          
          {/* Actions */}
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" size="sm" asChild>
              <Link href={`/nodes/${node.id}?tab=logs`}>
                <Terminal className="h-4 w-4 mr-1" /> {t("performancePage.logs")}
              </Link>
            </Button>
            <Button variant="outline" size="sm" asChild>
              <Link href={`/nodes/${node.id}?tab=live`}>
                <Activity className="h-4 w-4 mr-1" /> {t("performancePage.live")}
              </Link>
            </Button>
            <Button variant="outline" size="sm" asChild>
              <Link href={`/nodes/${node.id}`}>
                <ExternalLink className="h-4 w-4 mr-1" /> {t("performancePage.details")}
              </Link>
            </Button>
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}

// ============== Main Page ==============
export default function PerformancePage() {
  const { t } = useI18n();
  const metricLabel = useMetricLabel();
  const {
    loading, lastRefresh,
    search, setSearch, groupBy, setGroupBy, statusFilter, setStatusFilter,
    sortMode, setSortMode, onlyAlerts, setOnlyAlerts, topN, setTopN,
    timeRange, setTimeRange, autoRefresh, setAutoRefresh,
    selectedNodes, setSelectedNodes, pinnedNodes, collapsedGroups,
    drawerNode, setDrawerNode, drawerTimeseries,
    matrixNodes, groupedNodes,
    fetchData, handleSelectNode, handlePinNode, toggleGroup,
  } = usePerformanceDashboard();
  
  const groupLabel = (key: string) => {
    if (key === PINNED_GROUP_KEY) return t("performancePage.pinned");
    if (key !== NO_GROUP_KEY) return key;
    return groupBy === "os" ? t("performancePage.unknownOs") : groupBy === "tags" ? t("performancePage.untagged") : t("performancePage.ungrouped");
  };

  if (loading) {
    return (
      <main className="min-h-screen bg-background p-8">
        <div className="flex items-center justify-center py-12">
          <RefreshCw className="h-8 w-8 animate-spin" />
        </div>
      </main>
    );
  }
  
  return (
    <main className="min-h-screen bg-background p-6">
      <div className="max-w-[1800px] mx-auto">
{/* Header */}
        <div className="flex items-center justify-between mb-4 mt-3">
          <h1 className="text-2xl font-bold flex items-center gap-2">
            <Activity className="h-6 w-6 text-blue-500" />
            {t("nav.performance")}
          </h1>
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            {lastRefresh && <span>{t("performancePage.updated", { time: formatTime(lastRefresh) })}</span>}
            <BusyButton variant="ghost" size="sm" onAction={fetchData} aria-label={t("common.refresh")} title={t("common.refresh")}
              icon={<RefreshCw className="h-4 w-4" />} />
          </div>
        </div>
        
        {/* Filters Bar */}
        <Card className="mb-4">
          <CardContent className="py-3">
            <div className="flex flex-wrap items-center gap-3">
              {/* Search */}
              <div>
                <SearchInput value={search} onChange={setSearch} label={t("common.search")} className="w-[180px]" testId="performance-search" />
                {search && (
                  <button onClick={() => setSearch("")} className="absolute right-2 top-1/2 -translate-y-1/2">
                    <X className="h-4 w-4 text-muted-foreground" />
                  </button>
                )}
              </div>
              
              {/* Group By */}
              <Select value={groupBy} onValueChange={(v) => setGroupBy(v as GroupByMode)}>
                <SelectTrigger className="h-9 w-auto min-w-[130px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="group">{t("performancePage.byGroup")}</SelectItem>
                  <SelectItem value="os">{t("performancePage.byOs")}</SelectItem>
                  <SelectItem value="tags">{t("performancePage.byTags")}</SelectItem>
                </SelectContent>
              </Select>
              
              {/* Status Filter */}
              <Select value={statusFilter} onValueChange={(v) => setStatusFilter(v as StatusFilter)}>
                <SelectTrigger className="h-9 w-auto min-w-[120px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">{t("performancePage.allStates")}</SelectItem>
                  <SelectItem value="online">{t("common.online")}</SelectItem>
                  <SelectItem value="offline">{t("common.offline")}</SelectItem>
                  <SelectItem value="crit">{t("performancePage.critical")}</SelectItem>
                  <SelectItem value="warn">{t("performancePage.warningUp")}</SelectItem>
                </SelectContent>
              </Select>
              
              {/* Sort Mode */}
              <Select value={sortMode} onValueChange={(v) => setSortMode(v as SortMode)}>
                <SelectTrigger className="h-9 w-auto min-w-[110px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="worst">{t("performancePage.sortWorst")}</SelectItem>
                  <SelectItem value="alpha">A-Z</SelectItem>
                </SelectContent>
              </Select>
              
              {/* Only Alerts */}
              <div className="flex items-center gap-2">
                <Checkbox 
                  id="onlyAlerts" 
                  checked={onlyAlerts} 
                  onCheckedChange={(c) => setOnlyAlerts(!!c)} 
                />
                <label htmlFor="onlyAlerts" className="text-sm cursor-pointer">{t("performancePage.onlyAlerts")}</label>
              </div>
              
              {/* Top N */}
              <Select value={String(topN)} onValueChange={(v) => setTopN(parseInt(v))}>
                <SelectTrigger className="h-9 w-auto min-w-[90px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="10">{t("performancePage.top", { count: 10 })}</SelectItem>
                  <SelectItem value="25">{t("performancePage.top", { count: 25 })}</SelectItem>
                  <SelectItem value="50">{t("performancePage.top", { count: 50 })}</SelectItem>
                  <SelectItem value="100">{t("performancePage.top", { count: 100 })}</SelectItem>
                </SelectContent>
              </Select>
              
              {/* Time Range */}
              <Select value={timeRange} onValueChange={(v) => setTimeRange(v as TimeRange)}>
                <SelectTrigger className="h-9 w-auto min-w-[80px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {TIME_RANGES.map(r => (
                    <SelectItem key={r.value} value={r.value}>{r.label}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
              
              {/* Auto Refresh */}
              <div className="flex items-center gap-1">
                <span className="text-sm text-muted-foreground">{t("performancePage.autoRefresh")}</span>
                <Select value={autoRefresh} onValueChange={setAutoRefresh}>
                  <SelectTrigger className="h-9 w-auto min-w-[70px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {AUTO_REFRESH_OPTIONS.map(o => (
                      <SelectItem key={o.value} value={o.value}>{o.label ?? t("performancePage.off")}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
          </CardContent>
        </Card>
        
        {/* Hotspot Matrix */}
        <Card className="mb-4">
          <CardHeader className="py-3">
            <div className="flex items-center justify-between">
              <CardTitle className="text-base">{t("performancePage.matrixTitle")}</CardTitle>
              <div className="flex items-center gap-4 text-xs text-muted-foreground">
                <span className="flex items-center gap-1">
                  <div className="flex gap-0.5">
                    <div className="w-2 h-3 bg-blue-200 rounded-sm" />
                  </div>
                  0-40
                </span>
                <span className="flex items-center gap-1">
                  <div className="flex gap-0.5">
                    <div className="w-2 h-3 bg-blue-400 rounded-sm" />
                    <div className="w-2 h-3 bg-blue-400 rounded-sm" />
                  </div>
                  41-70
                </span>
                <span className="flex items-center gap-1">
                  <div className="flex gap-0.5">
                    <div className="w-2 h-3 bg-blue-600 rounded-sm" />
                    <div className="w-2 h-3 bg-blue-600 rounded-sm" />
                    <div className="w-2 h-3 bg-blue-600 rounded-sm" />
                  </div>
                  71-85
                </span>
                <span className="flex items-center gap-1">
                  <div className="flex gap-0.5">
                    <div className="w-2 h-3 bg-blue-800 rounded-sm" />
                    <div className="w-2 h-3 bg-blue-800 rounded-sm" />
                    <div className="w-2 h-3 bg-blue-800 rounded-sm" />
                    <div className="w-2 h-3 bg-blue-800 rounded-sm" />
                  </div>
                  &gt;85 ⚠
                </span>
              </div>
            </div>
          </CardHeader>
          <CardContent className="pt-0">
            {/* Matrix Header */}
            <div className="grid grid-cols-[24px_1fr_80px_80px_80px_60px_50px] gap-2 items-center py-2 px-2 text-xs font-medium text-muted-foreground border-b-2">
              <div></div>
              <div>{t("performancePage.col.node")}</div>
              <div className="flex items-center gap-1"><Cpu className="h-3 w-3" /> {metricLabel("cpu")}</div>
              <div className="flex items-center gap-1"><MemoryStick className="h-3 w-3" /> {metricLabel("ram")}</div>
              <div className="flex items-center gap-1"><HardDrive className="h-3 w-3" /> {metricLabel("disk")}</div>
              <div>{t("performancePage.col.worst")}</div>
              <div>{t("performancePage.col.last")}</div>
            </div>
            
            {/* Matrix Rows */}
            <div className="max-h-[300px] overflow-y-auto">
              {matrixNodes.map(node => (
                <HotspotRow 
                  key={node.nodeId}
                  node={node}
                  isSelected={selectedNodes.has(node.nodeId)}
                  isPinned={pinnedNodes.has(node.nodeId)}
                  onSelect={handleSelectNode}
                  onPin={handlePinNode}
                />
              ))}
              {matrixNodes.length === 0 && (
                <div className="py-8 text-center text-muted-foreground">{t("performancePage.noMatch")}</div>
              )}
            </div>
            
            {/* Matrix Actions */}
            {selectedNodes.size > 0 && (
              <div className="flex items-center gap-3 pt-3 border-t mt-2">
                <Button variant="outline" size="sm" onClick={() => {
                  selectedNodes.forEach(id => handlePinNode(id));
                  setSelectedNodes(new Set());
                }}>
                  <Star className="h-4 w-4 mr-1" /> {t("performancePage.pinSelected", { count: selectedNodes.size })}
                </Button>
                <Button variant="ghost" size="sm" onClick={() => setSelectedNodes(new Set())}>
                  {t("performancePage.resetSelection")}
                </Button>
              </div>
            )}
          </CardContent>
        </Card>
        
        {/* Grouped Node List */}
        <Card>
          <CardHeader className="py-3">
            <CardTitle className="text-base">{t("performancePage.listTitle")}</CardTitle>
          </CardHeader>
          <CardContent className="pt-0">
            {/* List Header */}
            <div className="grid grid-cols-[80px_1fr_140px_140px_140px_60px] gap-3 items-center py-2 px-3 text-xs font-medium text-muted-foreground border-b-2">
              <div>{t("common.status")}</div>
              <div>{t("performancePage.col.node")}</div>
              <div className="flex items-center gap-1"><Cpu className="h-3 w-3" /> {metricLabel("cpu")}</div>
              <div className="flex items-center gap-1"><MemoryStick className="h-3 w-3" /> {metricLabel("ram")}</div>
              <div className="flex items-center gap-1"><HardDrive className="h-3 w-3" /> {metricLabel("disk")}</div>
              <div>{t("performancePage.col.worst")}</div>
            </div>
            
            {/* Groups */}
            <div className="max-h-[500px] overflow-y-auto">
              {Object.entries(groupedNodes).map(([groupName, groupNodes]) => (
                <div key={groupName}>
                  {/* Group Header */}
                  <button 
                    className="w-full flex items-center gap-2 py-2 px-3 bg-muted/50 hover:bg-muted font-medium text-sm"
                    onClick={() => toggleGroup(groupName)}
                  >
                    {collapsedGroups.has(groupName) 
                      ? <ChevronRight className="h-4 w-4" /> 
                      : <ChevronDown className="h-4 w-4" />}
                    {groupLabel(groupName)} ({groupNodes.length})
                  </button>
                  
                  {/* Group Nodes */}
                  {!collapsedGroups.has(groupName) && groupNodes.map(node => (
                    <NodeListRow 
                      key={node.nodeId}
                      node={node}
                      isSelected={selectedNodes.has(node.nodeId)}
                      onSelect={(id) => handleSelectNode(id, false)}
                    />
                  ))}
                </div>
              ))}
              
              {Object.keys(groupedNodes).length === 0 && (
                <div className="py-8 text-center text-muted-foreground">{t("performancePage.noMatch")}</div>
              )}
            </div>
          </CardContent>
        </Card>
        
        {/* Node Details Drawer */}
        <NodeDetailsDrawer 
          node={drawerNode}
          timeseries={drawerTimeseries}
          onClose={() => setDrawerNode(null)}
        />
      </div>
    </main>
  );
}
