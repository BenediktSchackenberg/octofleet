"use client";
import type React from "react";

import { useI18n } from "@/lib/i18n-context";
import { useTabParam } from "@/hooks/useTabParam";
import { CRIT_PERCENT, WARN_PERCENT } from "@/lib/node-health";
import { useState, useEffect, useRef } from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Section } from "@/components/ui/facts";
import { Badge } from "@/components/ui/badge";

import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  Area,
  ComposedChart,
} from "recharts";
import { chartTooltip } from "@/lib/chart-theme";
import { RefreshCw, Cpu, MemoryStick, HardDrive, Network, Wifi, WifiOff, Play, Pause, Trash2, BarChart3, ScrollText, Cog, Bot, Zap, Check, Copy, History } from "lucide-react";
import { INLINE_ICON } from "@/components/ui/inline-icon";
import { API_BASE } from '@/lib/api-config';
import { formatDateTime, formatTime } from "@/lib/format";
import { copyText } from "@/lib/clipboard";
import { toTsv } from "@/lib/download";
import { SearchInput } from "@/components/ui/search-input";


interface LiveMetrics {
  cpu: number | null;
  memory: number | null;
  disk: number | null;
  netIn: number | null;
  netOut: number | null;
  timestamp: string | null;
}

interface MetricHistory {
  timestamp: number;
  time: string;
  cpu: number | null;
  memory: number | null;
  /** history only: the highest value in the bucket (the agent's sampled peaks) */
  cpuMax?: number | null;
  memoryMax?: number | null;
  disk: number | null;
  netIn: number | null;
  netOut: number | null;
}

interface Process {
  name: string;
  pid: number;
  cpu: number | null;
  memoryMb: number | null;
  user: string | null;
  /** which one it is: the command line, and the services it hosts (svchost) */
  commandLine?: string | null;
  services?: string[];
}

/** CPU cores and memory details (Windows agent, `system` event) */
interface SystemDetails {
  cpuCores: number[] | null;
  memory: { totalMb?: number; availableMb?: number; committedMb?: number; commitLimitMb?: number; cacheMb?: number } | null;
}

/** Under a process name: its services (svchost), otherwise its command line */
function processDetail(proc: Process): string | null {
  if (proc.services?.length) return proc.services.join(", ");
  return proc.commandLine || null;
}

interface LogEntry {
  id: number;
  logName: string;
  eventId: number;
  level: number;
  levelName: string | null;
  source: string | null;
  message: string | null;
  timestamp: string | null;
}

interface NetworkInterface {
  name: string;
  description: string;
  linkUp: boolean;
  speedMbps: number;
  rxBytesPerSec: number;
  txBytesPerSec: number;
  rxTotalMb: number;
  txTotalMb: number;
}

interface AgentLogEntry {
  timestamp: string;
  level: string;
  source: string;
  message: string;
  eventId?: number;
}

interface Props {
  nodeId: string;
  /** cpu / ram / disk: the metric the dashboard flagged (?highlight=), marked with its threshold */
  highlight?: string | null;
  /** more content for the Overview sub-tab only (the Linux agent's last inventory snapshot) */
  overviewExtra?: React.ReactNode;
  /** Windows event log entries come only from the Windows agent: without them (Linux) the Logs
   *  sub-tab and the Recent events card are left out */
  eventLog?: boolean;
}

export function PerformanceTab({ nodeId, highlight, overviewExtra, eventLog = true }: Props) {
  const { t } = useI18n();
  const [connected, setConnected] = useState(false);
  const [connecting, setConnecting] = useState(true);
  const [paused, setPaused] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [metrics, setMetrics] = useState<LiveMetrics | null>(null);
  const [history, setHistory] = useState<MetricHistory[]>([]);
  const [processes, setProcesses] = useState<Process[]>([]);
  const [system, setSystem] = useState<SystemDetails | null>(null);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  // Network: container bridges and veth pairs are folded away until asked for
  const [showVirtual, setShowVirtual] = useState(false);
  const [network, setNetwork] = useState<NetworkInterface[]>([]);
  const [agentLogs, setAgentLogs] = useState<AgentLogEntry[]>([]);
  const [reconnectCount, setReconnectCount] = useState(0);
  const tabs = (['overview', 'logs', 'processes', 'network', 'agent'] as const).filter(tab => eventLog || tab !== 'logs');
  const [activeTab, setActiveTab] = useTabParam<'overview' | 'logs' | 'processes' | 'network' | 'agent'>(
    'overview', tabs, 'perf', eventLog ? {} : { logs: 'overview' });
  const [logFilter, setLogFilter] = useState('');
  const [processSort, setProcessSort] = useState<'cpu' | 'memory' | 'name'>('cpu');
  const [timeRange, setTimeRange] = useState<'live' | '24h' | '7d' | '14d' | '30d'>('live');
  const [historicalData, setHistoricalData] = useState<MetricHistory[]>([]);
  const [loadingHistory, setLoadingHistory] = useState(false);
  
  const eventSourceRef = useRef<EventSource | null>(null);
  const reconnectTimeoutRef = useRef<NodeJS.Timeout | null>(null);
  // Whether the live stream should run (Live range, not paused): read by the reconnect timer, which
  // would otherwise see the values of the render that opened the stream
  const streamWantedRef = useRef(true);
  const logsEndRef = useRef<HTMLDivElement>(null);

  // Load historical data when timeRange changes
  const loadHistoricalData = async (range: '24h' | '7d' | '14d' | '30d') => {
    setLoadingHistory(true);
    const hoursMap = { '24h': 24, '7d': 168, '14d': 336, '30d': 720 };
    const intervalMap = { '24h': '15m', '7d': '1h', '14d': '6h', '30d': '1d' };
    const hours = hoursMap[range];
    const interval = intervalMap[range];
    
    try {
      const token = localStorage.getItem('token');
      const res = await fetch(
        `${API_BASE}/nodes/${nodeId}/metrics/history?hours=${hours}&interval=${interval}`,
        { headers: { 'Authorization': `Bearer ${token}` } }
      );
      if (res.ok) {
        const json = await res.json();
        const data = json.data.map((d: any) => ({
          timestamp: new Date(d.timestamp).getTime(),
          time: formatDateTime(d.timestamp, {
            day: '2-digit',
            month: '2-digit',
            hour: '2-digit',
            minute: '2-digit'
          }),
          cpu: d.cpu,
          memory: d.memory,
          cpuMax: d.cpuMax ?? null,
          memoryMax: d.memoryMax ?? null,
          disk: d.disk,
          netIn: d.netIn,
          netOut: d.netOut
        }));
        setHistoricalData(data);
      }
    } catch (e) {
      console.error('Failed to load historical data:', e);
    } finally {
      setLoadingHistory(false);
    }
  };

  // Close the live stream and any pending reconnect (history range or paused)
  const disconnect = () => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
    if (reconnectTimeoutRef.current) {
      clearTimeout(reconnectTimeoutRef.current);
      reconnectTimeoutRef.current = null;
    }
    setConnected(false);
    setConnecting(false);
    setError(null);
  };

  useEffect(() => {
    streamWantedRef.current = timeRange === 'live' && !paused;
    if (timeRange !== 'live') {
      loadHistoricalData(timeRange);
      // The history comes from the server's stored metrics: no live stream meanwhile
      disconnect();
    } else {
      setHistoricalData([]);
      if (!paused) {
        connect();
      }
    }
  }, [timeRange]);

  const connect = () => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
    }
    if (reconnectTimeoutRef.current) {
      clearTimeout(reconnectTimeoutRef.current);
    }
    
    setConnecting(true);
    setError(null);
    
    const token = localStorage.getItem('token');
    const url = `${API_BASE}/live/${nodeId}?token=${token}`;
    
    const es = new EventSource(url);
    eventSourceRef.current = es;
    
    es.onopen = () => {
      setConnected(true);
      setConnecting(false);
      setReconnectCount(0);
      setError(null);
    };
    
    es.onerror = () => {
      setConnected(false);
      setConnecting(false);
      
      const backoff = Math.min(1000 * Math.pow(2, reconnectCount), 30000);
      setError(t("nodeTools.connectionLost", { seconds: backoff / 1000 }));
      setReconnectCount(prev => prev + 1);
      
      reconnectTimeoutRef.current = setTimeout(() => {
        if (streamWantedRef.current) {
          connect();
        }
      }, backoff);
    };
    
    es.addEventListener('metrics', (e) => {
      const { data } = JSON.parse(e.data);
      setMetrics(data);
      
      const now = Date.now();
      const timeStr = formatTime(now, { 
        hour: '2-digit', 
        minute: '2-digit', 
        second: '2-digit' 
      });
      
      setHistory(prev => {
        const newHistory = [...prev, {
          timestamp: now,
          time: timeStr,
          cpu: data.cpu,
          memory: data.memory,
          disk: data.disk,
          netIn: data.netIn,
          netOut: data.netOut
        }];
        return newHistory.slice(-60);
      });
    });

    es.addEventListener('processes', (e) => {
      const { data } = JSON.parse(e.data);
      setProcesses(data);
    });
    
    es.addEventListener('logs', (e) => {
      const { data } = JSON.parse(e.data);
      setLogs(prev => {
        const newLogs = [...prev, ...data];
        return newLogs.slice(-500);
      });
    });
    
    es.addEventListener('network', (e) => {
      const { data } = JSON.parse(e.data);
      if (data?.interfaces) {
        setNetwork(data.interfaces);
      }
    });
    
    es.addEventListener('system', (e) => {
      const { data } = JSON.parse(e.data);
      if (data) setSystem({ cpuCores: data.cpuCores ?? null, memory: data.memory ?? null });
    });

    es.addEventListener('agentLogs', (e) => {
      const { data } = JSON.parse(e.data);
      if (data?.logs) {
        setAgentLogs(data.logs);
      }
    });
  };

  useEffect(() => {
    if (streamWantedRef.current) connect();
    
    return () => {
      if (eventSourceRef.current) {
        eventSourceRef.current.close();
      }
      if (reconnectTimeoutRef.current) {
        clearTimeout(reconnectTimeoutRef.current);
      }
    };
  }, [nodeId]);

  const togglePause = () => {
    if (paused) {
      setPaused(false);
      streamWantedRef.current = timeRange === 'live';
      if (timeRange === 'live') connect();
    } else {
      setPaused(true);
      streamWantedRef.current = false;
      disconnect();
    }
  };

  // The badge tells the state of this tab's data, not the node's (that is in the page header):
  // Live / Connecting / Connection lost only while the Live range streams; History and Paused neutral
  const neutralBadge = "bg-muted text-muted-foreground border-border";
  const streamBadge = timeRange !== 'live'
    ? { cls: neutralBadge, icon: <History className="h-3 w-3 mr-1" />, label: t("nodeTools.historyBadge"), state: "history" }
    : paused
      ? { cls: neutralBadge, icon: <Pause className="h-3 w-3 mr-1" />, label: t("nodeTools.pausedBadge"), state: "paused" }
      : connected
        ? { cls: "bg-green-500/10 text-green-500 border-green-500/30", icon: <Wifi className="h-3 w-3 mr-1" />, label: t("nodeTools.liveBadge"), state: "live" }
        : connecting
          ? { cls: "bg-yellow-500/10 text-yellow-500 border-yellow-500/30", icon: <RefreshCw className="h-3 w-3 mr-1 animate-spin" />, label: t("nodeTools.connecting"), state: "connecting" }
          : { cls: "bg-red-500/10 text-red-500 border-red-500/30", icon: <WifiOff className="h-3 w-3 mr-1" />, label: t("nodeTools.disconnected"), state: "lost" };

  // Time axis: a timestamp axis with horizontal labels; the label shortens with the range
  const tickLabel = (ts: number) => timeRange === 'live'
    ? formatTime(ts, { hour: '2-digit', minute: '2-digit', second: '2-digit' })
    : timeRange === '24h'
      ? formatTime(ts, { hour: '2-digit', minute: '2-digit' })
      : formatDateTime(ts, { day: '2-digit', month: '2-digit', ...(timeRange === '7d' ? { hour: '2-digit', minute: '2-digit' } : {}) });
  const tooltipLabel = (ts: number) => timeRange === 'live'
    ? formatTime(ts, { hour: '2-digit', minute: '2-digit', second: '2-digit' })
    : formatDateTime(ts, { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });

  const currentCpu = metrics?.cpu ?? 0;
  const currentMem = metrics?.memory ?? 0;
  const currentDisk = metrics?.disk ?? 0;
  const currentNetIn = metrics?.netIn ?? 0;
  const currentNetOut = metrics?.netOut ?? 0;

  // Copy for troubleshooting: one entry with its whole message, or the rows shown as tab-separated text
  const [copiedLog, setCopiedLog] = useState<string | null>(null);
  const copyLog = async (key: string, text: string) => {
    if (await copyText(text)) {
      setCopiedLog(key);
      setTimeout(() => setCopiedLog(c => (c === key ? null : c)), 1500);
    }
  };
  const logText = (log: LogEntry) => [
    `${t("nodeTools.col.time")}: ${log.timestamp ?? ""}`,
    `${t("nodeTools.col.level")}: ${log.levelName ?? log.level}`,
    `${t("nodeTools.col.log")}: ${log.logName}`,
    `${t("nodeTools.col.eventId")}: ${log.eventId}`,
    `${t("nodeTools.col.source")}: ${log.source ?? ""}`,
    `${t("nodeTools.col.message")}: ${log.message ?? ""}`,
  ].join("\n");
  const logRowsText = (rows: LogEntry[]) => toTsv(
    ["time", "level", "log", "eventId", "source", "message"].map(c => t(`nodeTools.col.${c}`)),
    rows.map(l => [l.timestamp ?? "", l.levelName ?? l.level, l.logName, l.eventId, l.source ?? "", l.message ?? ""]));

  const filteredLogs = logs.filter(log => {
    if (!logFilter) return true;
    const search = logFilter.toLowerCase();
    return (
      log.message?.toLowerCase().includes(search) ||
      log.source?.toLowerCase().includes(search) ||
      log.logName.toLowerCase().includes(search)
    );
  });

  const sortedProcesses = [...processes].sort((a, b) => {
    if (processSort === 'cpu') return (b.cpu || 0) - (a.cpu || 0);
    if (processSort === 'memory') return (b.memoryMb || 0) - (a.memoryMb || 0);
    return a.name.localeCompare(b.name);
  });

  const getLevelBadge = (level: number, levelName: string | null) => {
    const name = levelName || `Level ${level}`;
    if (level <= 2) return <Badge variant="destructive">{name}</Badge>;
    if (level === 3) return <Badge className="bg-yellow-500">{name}</Badge>;
    return <Badge variant="outline">{name}</Badge>;
  };

  return (
    <div className="space-y-4">
      {/* Connection Status & Controls */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <Badge variant="outline" className={streamBadge.cls} data-testid="perf-stream-badge" data-state={streamBadge.state}>
            {streamBadge.icon} {streamBadge.label}
          </Badge>
          {error && timeRange === 'live' && !paused && <span className="text-sm text-muted-foreground">{error}</span>}
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={togglePause} disabled={timeRange !== 'live'}
            title={t(paused ? "nodeTools.resume" : "nodeTools.pause")} aria-label={t(paused ? "nodeTools.resume" : "nodeTools.pause")}>
            {paused ? <Play className="h-4 w-4" /> : <Pause className="h-4 w-4" />}
          </Button>
          {/* Refresh: reconnects the live stream, or reloads the chosen history range */}
          <Button variant="outline" size="sm" title={t("common.refresh")} aria-label={t("common.refresh")}
            onClick={() => (timeRange === 'live' ? (paused ? undefined : connect()) : loadHistoricalData(timeRange))}
            disabled={timeRange === 'live' ? (connecting || paused) : loadingHistory}>
            <RefreshCw className={`h-4 w-4 ${connecting || loadingHistory ? 'animate-spin' : ''}`} />
          </Button>
        </div>
      </div>

      {/* Sub-Tabs */}
      <div className="flex gap-1 border-b">
        {tabs.map(tab => (
          <button
            key={tab}
            onClick={() => setActiveTab(tab)}
            className={`px-4 py-2 text-sm font-medium border-b-2 transition-colors ${
              activeTab === tab 
                ? 'border-primary text-primary' 
                : 'border-transparent text-muted-foreground hover:text-foreground'
            }`}
          >
            {tab === 'overview' && <><BarChart3 className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.tabs.overview")}</>}
            {tab === 'logs' && <><ScrollText className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.tabs.logs", { count: logs.length })}</>}
            {tab === 'processes' && <><Cog className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.tabs.processes", { count: processes.length })}</>}
            {tab === 'network' && <><Network className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.tabs.network", { count: network.length })}</>}
            {tab === 'agent' && <><Bot className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.tabs.agent", { count: agentLogs.length })}</>}
          </button>
        ))}
      </div>

      {/* Overview Tab */}
      {activeTab === 'overview' && (
        <div className="space-y-4">
          {/* Current Metrics Cards */}
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <Card className={highlight === "cpu" ? "ring-2 ring-amber-500" : undefined} aria-current={highlight === "cpu" ? "true" : undefined}>
              <CardContent className="pt-4">
                {highlight === "cpu" && <p className="mb-2 text-xs text-amber-500">{t("nodeTools.performance.flagged", { warn: WARN_PERCENT, crit: CRIT_PERCENT })}</p>}
                <div className="flex items-center gap-2">
                  <Cpu className="h-5 w-5 text-blue-500" />
                  <div>
                    <p className="text-sm text-muted-foreground">CPU</p>{/* i18n-ignore */}
                    <p className="text-2xl font-bold">{currentCpu.toFixed(1)}%</p>
                  </div>
                </div>
                <div className="mt-2 h-2 bg-secondary rounded-full overflow-hidden">
                  <div 
                    className="h-full bg-blue-500 transition-all duration-500"
                    style={{ width: `${Math.min(currentCpu, 100)}%` }}
                  />
                </div>
              </CardContent>
            </Card>

            <Card className={highlight === "ram" ? "ring-2 ring-amber-500" : undefined} aria-current={highlight === "ram" ? "true" : undefined}>
              <CardContent className="pt-4">
                {highlight === "ram" && <p className="mb-2 text-xs text-amber-500">{t("nodeTools.performance.flagged", { warn: WARN_PERCENT, crit: CRIT_PERCENT })}</p>}
                <div className="flex items-center gap-2">
                  <MemoryStick className="h-5 w-5 text-green-500" />
                  <div>
                    <p className="text-sm text-muted-foreground">RAM</p>{/* i18n-ignore */}
                    <p className="text-2xl font-bold">{currentMem.toFixed(1)}%</p>
                  </div>
                </div>
                <div className="mt-2 h-2 bg-secondary rounded-full overflow-hidden">
                  <div 
                    className="h-full bg-green-500 transition-all duration-500"
                    style={{ width: `${Math.min(currentMem, 100)}%` }}
                  />
                </div>
              </CardContent>
            </Card>

            <Card className={highlight === "disk" ? "ring-2 ring-amber-500" : undefined} aria-current={highlight === "disk" ? "true" : undefined}>
              <CardContent className="pt-4">
                {highlight === "disk" && <p className="mb-2 text-xs text-amber-500">{t("nodeTools.performance.flagged", { warn: WARN_PERCENT, crit: CRIT_PERCENT })}</p>}
                <div className="flex items-center gap-2">
                  <HardDrive className="h-5 w-5 text-purple-500" />
                  <div>
                    <p className="text-sm text-muted-foreground">{t("nodeTools.disk")}</p>
                    <p className="text-2xl font-bold">{currentDisk.toFixed(1)}%</p>
                  </div>
                </div>
                <div className="mt-2 h-2 bg-secondary rounded-full overflow-hidden">
                  <div 
                    className="h-full bg-purple-500 transition-all duration-500"
                    style={{ width: `${Math.min(currentDisk, 100)}%` }}
                  />
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardContent className="pt-4">
                <div className="flex items-center gap-2">
                  <Network className="h-5 w-5 text-orange-500" />
                  <div>
                    <p className="text-sm text-muted-foreground">{t("nodeTools.network")}</p>
                    <p className="text-lg font-bold">
                      ↓{currentNetIn.toFixed(1)} ↑{currentNetOut.toFixed(1)}
                    </p>
                    <p className="text-xs text-muted-foreground">MB/s</p>
                  </div>
                </div>
              </CardContent>
            </Card>
          </div>

          {/* Live CPU & Memory Chart */}
          <Card>
            <CardHeader className="pb-2">
              <div className="flex items-center justify-between">
                <div>
                  <CardTitle className="text-lg">{t(timeRange === "live" ? "nodeTools.performance.cpuRamLive" : "nodeTools.performance.cpuRamHistory")}</CardTitle>
                  <CardDescription>
                    {timeRange === 'live' && t("nodeTools.performance.rangeLive")}
                    {timeRange === '24h' && t("nodeTools.performance.range24h")}
                    {timeRange === '7d' && t("nodeTools.performance.range7d")}
                    {timeRange === '14d' && t("nodeTools.performance.range14d")}
                    {timeRange === '30d' && t("nodeTools.performance.range30d")}
                  </CardDescription>
                </div>
                <div className="flex gap-1">
                  {(['live', '24h', '7d', '14d', '30d'] as const).map(range => (
                    <Button
                      key={range}
                      variant={timeRange === range ? 'default' : 'outline'}
                      size="sm"
                      onClick={() => setTimeRange(range)}
                      disabled={loadingHistory}
                    >
                      {range === 'live' ? <><Zap aria-hidden="true" />{t("nodeTools.liveBadge")}</> : range}
                    </Button>
                  ))}
                </div>
              </div>
            </CardHeader>
            <CardContent>
              <div className="h-64">
                {loadingHistory ? (
                  <div className="flex items-center justify-center h-full text-muted-foreground">
                    <RefreshCw className="h-5 w-5 animate-spin mr-2" /> {t("nodeTools.loadingHistory")}
                  </div>
                ) : (timeRange === 'live' ? history : historicalData).length > 0 ? (
                  <ResponsiveContainer width="100%" height="100%">
                    <ComposedChart data={timeRange === 'live' ? history : historicalData}>
                      <CartesianGrid strokeDasharray="3 3" className="stroke-muted" />
                      <XAxis
                        dataKey="timestamp"
                        type="number"
                        scale="time"
                        domain={['dataMin', 'dataMax']}
                        tick={{ fontSize: 10 }}
                        tickFormatter={tickLabel}
                        minTickGap={48}
                        height={30}
                      />
                      <YAxis domain={[0, 100]} tick={{ fontSize: 10 }} />
                      <Tooltip
                        {...chartTooltip}
                        labelFormatter={(label) => tooltipLabel(Number(label))}
                        formatter={(value: number | undefined) => value !== undefined ? `${value.toFixed(1)}%` : ""}
                      />
                      <Area type="monotone" dataKey="cpu" name="CPU" stroke="#3b82f6" fill="#3b82f6" fillOpacity={0.3} isAnimationActive={false} />
                      <Area type="monotone" dataKey="memory" name="RAM" stroke="#22c55e" fill="#22c55e" fillOpacity={0.3} isAnimationActive={false} />
                      {/* the peaks in each period (history only): a short spike between two averages stays visible */}
                      {timeRange !== 'live' && (
                        <Line type="monotone" dataKey="cpuMax" name={t("nodeTools.performance.cpuPeak")} stroke="#3b82f6" strokeDasharray="4 3"
                          strokeWidth={1} dot={false} connectNulls isAnimationActive={false} />
                      )}
                      {timeRange !== 'live' && (
                        <Line type="monotone" dataKey="memoryMax" name={t("nodeTools.performance.memoryPeak")} stroke="#22c55e" strokeDasharray="4 3"
                          strokeWidth={1} dot={false} connectNulls isAnimationActive={false} />
                      )}
                    </ComposedChart>
                  </ResponsiveContainer>
                ) : (
                  <div className="flex items-center justify-center h-full text-muted-foreground">
                    {connecting ? <><RefreshCw className="h-5 w-5 animate-spin mr-2" /> {t("nodeTools.connecting")}</> : <>{t("nodeTools.waitingForData")}</>}
                  </div>
                )}
              </div>
            </CardContent>
          </Card>

          {/* Quick Stats Row */}
          <div className="grid md:grid-cols-2 gap-4">
            {/* Top Processes */}
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-lg">{t("nodeTools.topProcesses")}</CardTitle>
              </CardHeader>
              <CardContent>
                <div className="space-y-2">
                  {sortedProcesses.slice(0, 5).map((proc, i) => (
                    <div key={i} className="flex justify-between items-center gap-3 text-sm">
                      <span className="min-w-0 truncate" title={proc.commandLine || undefined}>
                        {proc.name}
                        {processDetail(proc) && <span className="ml-2 text-xs text-muted-foreground">{processDetail(proc)}</span>}
                      </span>
                      <span className="text-muted-foreground">{proc.cpu?.toFixed(1)}%</span>
                    </div>
                  ))}
                  {processes.length === 0 && <p className="text-muted-foreground text-sm">{t("nodeDetail.noData")}</p>}
                </div>
              </CardContent>
            </Card>

            {/* Recent Logs (Windows event log) */}
            {eventLog && <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-lg">{t("nodeTools.performance.recentEvents")}</CardTitle>
              </CardHeader>
              <CardContent>
                <div className="space-y-2">
                  {logs.slice(-5).reverse().map((log, i) => (
                    <div key={i} className="flex items-center gap-2 text-sm">
                      <span className="text-xs text-muted-foreground">
                        {log.timestamp ? formatTime(log.timestamp) : ''}
                      </span>
                      {getLevelBadge(log.level, log.levelName)}
                      <span className="truncate">{log.source}</span>
                    </div>
                  ))}
                  {logs.length === 0 && <p className="text-muted-foreground text-sm">{t("nodeTools.noLogs")}</p>}
                </div>
              </CardContent>
            </Card>}
          </div>
          {/* CPU cores and memory details from the live data (Windows agent) */}
          {system && (system.cpuCores?.length || system.memory) && (
            <div className="grid gap-4 md:grid-cols-2">
              {system.cpuCores && system.cpuCores.length > 0 && (
                <Card>
                  <CardHeader className="pb-2">
                    <CardTitle className="text-lg">{t("nodeTools.logicalCpus", { count: system.cpuCores.length })}</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <div className="grid grid-cols-4 gap-2 sm:grid-cols-6 lg:grid-cols-8">
                      {system.cpuCores.map((value, index) => (
                        <div key={index} className="rounded border p-2 text-center" title={`CPU ${index}: ${value.toFixed(0)}%`}>{/* i18n-ignore */}
                          <div className="text-xs text-muted-foreground">{index}</div>
                          <div className={`text-sm tabular-nums ${value >= CRIT_PERCENT ? "text-red-500" : value >= WARN_PERCENT ? "text-amber-500" : ""}`}>{value.toFixed(0)}%</div>{/* i18n-ignore */}
                        </div>
                      ))}
                    </div>
                  </CardContent>
                </Card>
              )}
              {system.memory && (
                <Card>
                  <CardHeader className="pb-2">
                    <CardTitle className="text-lg">{t("nodeTools.memoryDetails")}</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm">
                      {([
                        ["totalMb", "nodeTools.memory.total"], ["availableMb", "nodeTools.memory.available"],
                        ["committedMb", "nodeTools.memory.committed"], ["commitLimitMb", "nodeTools.memory.commitLimit"],
                        ["cacheMb", "nodeTools.memory.cache"],
                      ] as const).filter(([key]) => system.memory?.[key] != null).map(([key, label]) => (
                        <div key={key} className="contents">
                          <dt className="text-muted-foreground">{t(label)}</dt>
                          <dd className="text-right tabular-nums">{((system.memory?.[key] ?? 0) / 1024).toFixed(1)} GB</dd>{/* i18n-ignore */}
                        </div>
                      ))}
                    </dl>
                  </CardContent>
                </Card>
              )}
            </div>
          )}
          {overviewExtra}
        </div>
      )}

      {/* Logs Tab */}
      {activeTab === 'logs' && eventLog && (
        <Card>
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between">
              <CardTitle className="text-lg">{t("nodeTools.performance.windowsEventLogs")}</CardTitle>
              <div className="flex items-center gap-2">
                <div>
                  <SearchInput value={logFilter} onChange={setLogFilter} label={t("nodeTools.filterLogs")} className="w-64" testId="agent-log-filter" />
                </div>
                <Button variant="outline" size="sm" data-testid="logs-copy-rows" title={t("nodeTools.copyRowsHelp")}
                  disabled={filteredLogs.length === 0} onClick={() => copyLog("rows", logRowsText(filteredLogs.slice(-100).reverse()))}>
                  {copiedLog === "rows" ? <Check className="h-4 w-4" aria-hidden="true" /> : <Copy className="h-4 w-4" aria-hidden="true" />}
                  {copiedLog === "rows" ? t("nodeTools.copied") : t("nodeTools.copyRows")}
                </Button>
                <Button variant="outline" size="sm" onClick={() => setLogs([])}>
                  <Trash2 className="h-4 w-4" />
                </Button>
              </div>
            </div>
          </CardHeader>
          <CardContent>
            <div className="max-h-[500px] overflow-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-[100px]">{t("nodeTools.col.time")}</TableHead>
                    <TableHead className="w-[100px]">{t("nodeTools.col.level")}</TableHead>
                    <TableHead className="w-[150px]">{t("nodeTools.col.source")}</TableHead>
                    <TableHead>{t("nodeTools.col.message")}</TableHead>
                    <TableHead className="w-10"><span className="sr-only">{t("nodeTools.copyEvent")}</span></TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredLogs.slice(-100).reverse().map((log, i) => (
                    <TableRow key={i}>
                      <TableCell className="text-xs">
                        {log.timestamp ? formatTime(log.timestamp) : ''}
                      </TableCell>
                      <TableCell>{getLevelBadge(log.level, log.levelName)}</TableCell>
                      <TableCell className="text-xs truncate max-w-[150px]">{log.source}</TableCell>
                      <TableCell className="text-xs truncate max-w-[400px]" title={log.message ?? undefined}>{log.message}</TableCell>
                      <TableCell className="p-1">
                        <button type="button" onClick={() => copyLog(`log-${i}`, logText(log))} data-testid="logs-copy"
                          aria-label={t("nodeTools.copyEvent")} title={t("nodeTools.copyEvent")}
                          className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground">
                          {copiedLog === `log-${i}` ? <Check className="h-3.5 w-3.5" aria-hidden="true" /> : <Copy className="h-3.5 w-3.5" aria-hidden="true" />}
                        </button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              {filteredLogs.length === 0 && (
                <p className="text-center text-muted-foreground py-8">{t("nodeTools.noLogs")}</p>
              )}
              <div ref={logsEndRef} />
            </div>
          </CardContent>
        </Card>
      )}

      {/* Processes Tab */}
      {activeTab === 'processes' && (
        <Card>
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between">
              <CardTitle className="text-lg">{t("nodeTools.runningProcesses")}</CardTitle>
              <div className="flex gap-2">
                <Button variant={processSort === 'cpu' ? 'default' : 'outline'} size="sm" onClick={() => setProcessSort('cpu')}>CPU</Button>{/* i18n-ignore */}
                <Button variant={processSort === 'memory' ? 'default' : 'outline'} size="sm" onClick={() => setProcessSort('memory')}>RAM</Button>{/* i18n-ignore */}
                <Button variant={processSort === 'name' ? 'default' : 'outline'} size="sm" onClick={() => setProcessSort('name')}>{t("common.name")}</Button>
              </div>
            </div>
          </CardHeader>
          <CardContent>
            <div className="max-h-[500px] overflow-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{t("common.name")}</TableHead>
                    <TableHead className="w-[80px]">PID</TableHead>{/* i18n-ignore */}
                    <TableHead className="w-[100px]">CPU %</TableHead>{/* i18n-ignore */}
                    <TableHead className="w-[100px]">RAM MB</TableHead>{/* i18n-ignore */}
                    <TableHead>{t("nodeTools.col.user")}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {sortedProcesses.map((proc, i) => (
                    <TableRow key={i}>
                      <TableCell className="max-w-[480px]">
                        <span className="font-mono text-sm">{proc.name}</span>
                        {processDetail(proc) && (
                          <span className="block truncate text-xs text-muted-foreground" title={proc.commandLine || processDetail(proc) || undefined}>
                            {processDetail(proc)}
                          </span>
                        )}
                      </TableCell>
                      <TableCell className="text-muted-foreground">{proc.pid}</TableCell>
                      <TableCell>
                        <div className="flex items-center gap-2">
                          <div className="w-16 h-2 bg-secondary rounded-full overflow-hidden">
                            <div className="h-full bg-blue-500" style={{ width: `${Math.min(proc.cpu || 0, 100)}%` }} />
                          </div>
                          <span className="text-xs">{proc.cpu?.toFixed(1)}</span>
                        </div>
                      </TableCell>
                      <TableCell>{proc.memoryMb?.toFixed(0)}</TableCell>
                      <TableCell className="text-xs text-muted-foreground">{proc.user || '-'}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              {processes.length === 0 && (
                <p className="text-center text-muted-foreground py-8">{t("nodeTools.noProcesses")}</p>
              )}
            </div>
          </CardContent>
        </Card>
      )}

      {/* Network Tab */}
      {activeTab === 'network' && (() => {
        // the physical interfaces first; container bridges and veth pairs (often dozens) folded away
        const virtual = (name: string) => /^(veth|br-|docker|virbr|vnet|tap|tun|cni|flannel|cali|lo$)/.test(name);
        const physical = network.filter((iface) => !virtual(iface.name));
        const others = network.filter((iface) => virtual(iface.name));
        const rate = (bytes: number) => `${(bytes / 1024 / 1024).toFixed(2)} MB/s`; // i18n-ignore
        const rows = (list: NetworkInterface[]) => list.map((iface) => (
          <TableRow key={iface.name}>
            <TableCell>
              <span className="font-medium">{iface.name}</span>
              {iface.description && iface.description !== iface.name && (
                <span className="block text-xs text-muted-foreground">{iface.description}</span>
              )}
            </TableCell>
            <TableCell className={iface.linkUp ? "text-green-600 dark:text-green-500" : "text-muted-foreground"}>
              {iface.linkUp ? t("nodeTools.linkUp") : t("nodeTools.linkDown")}
            </TableCell>
            <TableCell className="text-right tabular-nums text-muted-foreground">{iface.speedMbps ? `${iface.speedMbps} Mbps` : "-"}</TableCell>{/* i18n-ignore */}
            <TableCell className="text-right tabular-nums">{rate(iface.rxBytesPerSec)}</TableCell>
            <TableCell className="text-right tabular-nums text-muted-foreground">{t("nodeTools.mbTotal", { value: iface.rxTotalMb.toFixed(0) })}</TableCell>
            <TableCell className="text-right tabular-nums">{rate(iface.txBytesPerSec)}</TableCell>
            <TableCell className="text-right tabular-nums text-muted-foreground">{t("nodeTools.mbTotal", { value: iface.txTotalMb.toFixed(0) })}</TableCell>
          </TableRow>
        ));
        return (
          <Section title={t("nodeTools.networkInterfaces")} icon={Network}>
            {network.length === 0 ? (
              <p className="text-sm text-muted-foreground">{t("nodeTools.noNetworkData")}</p>
            ) : (
              <>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t("nodeTools.col.interface")}</TableHead>
                      <TableHead>{t("nodeTools.col.state")}</TableHead>
                      <TableHead className="text-right">{t("nodeTools.col.speed")}</TableHead>
                      <TableHead className="text-right">{t("nodeTools.download")}</TableHead>
                      <TableHead className="text-right">{t("nodeTools.col.received")}</TableHead>
                      <TableHead className="text-right">{t("nodeTools.upload")}</TableHead>
                      <TableHead className="text-right">{t("nodeTools.col.sent")}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {rows(physical)}
                    {showVirtual && rows(others)}
                  </TableBody>
                </Table>
                {others.length > 0 && (
                  <Button variant="ghost" size="sm" className="mt-2" onClick={() => setShowVirtual((v) => !v)}>
                    {showVirtual ? t("nodeTools.hideVirtual") : t("nodeTools.showVirtual", { count: others.length })}
                  </Button>
                )}
              </>
            )}
          </Section>
        );
      })()}

      {/* Agent Logs Tab */}
      {activeTab === 'agent' && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-lg">{t("nodeTools.agentLogs")}</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="max-h-[500px] overflow-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-[100px]">{t("nodeTools.col.time")}</TableHead>
                    <TableHead className="w-[80px]">{t("nodeTools.col.level")}</TableHead>
                    <TableHead className="w-[150px]">{t("nodeTools.col.source")}</TableHead>
                    <TableHead>{t("nodeTools.col.message")}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {agentLogs.map((log, i) => (
                    <TableRow key={i}>
                      <TableCell className="text-xs">
                        {formatTime(log.timestamp)}
                      </TableCell>
                      <TableCell>
                        <Badge variant={log.level === 'Error' ? 'destructive' : log.level === 'Warning' ? 'secondary' : 'outline'}>
                          {log.level}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-xs">{log.source}</TableCell>
                      <TableCell className="text-xs truncate max-w-[400px]">{log.message}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              {agentLogs.length === 0 && (
                <p className="text-center text-muted-foreground py-8">{t("nodeTools.noAgentLogs")}</p>
              )}
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
