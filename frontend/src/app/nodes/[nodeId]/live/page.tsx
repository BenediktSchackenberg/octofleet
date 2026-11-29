"use client";
import { useI18n } from "@/lib/i18n-context";
import { AlertTriangle, BarChart3, Bot, Cog, Loader2, Monitor, Network, Pause, Play, Radio, RefreshCw, ScrollText, Square, TrendingUp } from "lucide-react";
import { INLINE_ICON, ColorDot } from "@/components/ui/inline-icon";
import { useTabParam } from "@/hooks/useTabParam";
import { apiClient } from "@/lib/api-client";

import { useEffect, useState, useRef } from "react";
import { useParams } from "next/navigation";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import Link from "next/link";
import { API_BASE } from '@/lib/api-config';
import { formatTime } from "@/lib/format";



interface Metrics {
  cpu: number | null;
  memory: number | null;
  disk: number | null;
  netIn: number | null;
  netOut: number | null;
  timestamp: string | null;
}

interface Process {
  name: string;
  pid: number;
  cpu: number | null;
  memoryMb: number | null;
  user: string | null;
}

interface MetricHistory {
  timestamp: number;
  cpu: number;
  memory: number;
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

export default function LiveViewPage() {
  const { t } = useI18n();
  const params = useParams();
  const nodeId = params.nodeId as string;
  
  const [connected, setConnected] = useState(false);
  const [connecting, setConnecting] = useState(true);
  const [reconnectCount, setReconnectCount] = useState(0);
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [processes, setProcesses] = useState<Process[]>([]);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [network, setNetwork] = useState<NetworkInterface[]>([]);
  const [agentLogs, setAgentLogs] = useState<AgentLogEntry[]>([]);
  const [history, setHistory] = useState<MetricHistory[]>([]);
  const [lastHeartbeat, setLastHeartbeat] = useState<number>(0);
  const [error, setError] = useState<string | null>(null);
  const [paused, setPaused] = useState(false);
  const [activeTab, setActiveTab] = useTabParam<'overview' | 'logs' | 'processes' | 'performance' | 'network' | 'agentLogs' | 'screen'>('overview', ['overview', 'logs', 'processes', 'performance', 'network', 'agentLogs', 'screen']);
  const [screenActive, setScreenActive] = useState(false);
  const [screenImage, setScreenImage] = useState<string | null>(null);
  const [screenQuality, setScreenQuality] = useState(50);
  const screenIntervalRef = useRef<NodeJS.Timeout | null>(null);
  const [logFilter, setLogFilter] = useState('');
  
  const eventSourceRef = useRef<EventSource | null>(null);
  const logsEndRef = useRef<HTMLDivElement>(null);
  const reconnectTimeoutRef = useRef<NodeJS.Timeout | null>(null);

  const connect = () => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
    }
    if (reconnectTimeoutRef.current) {
      clearTimeout(reconnectTimeoutRef.current);
    }
    
    setConnecting(true);
    setError(null);
    
    // Use JWT token if available, otherwise fall back to API key
    const token = localStorage.getItem('token') || process.env.NEXT_PUBLIC_API_KEY || '';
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
      
      // Exponential backoff: 1s, 2s, 4s, 8s, 16s, max 30s
      const backoff = Math.min(1000 * Math.pow(2, reconnectCount), 30000);
      setError(t("nodeTools.connectionLost", { seconds: backoff / 1000 }));
      setReconnectCount(prev => prev + 1);
      
      reconnectTimeoutRef.current = setTimeout(() => {
        if (!paused) {
          connect();
        }
      }, backoff);
    };
    
    es.addEventListener('connected', (e) => {
      const data = JSON.parse(e.data);
    });
    
    es.addEventListener('metrics', (e) => {
      const { data } = JSON.parse(e.data);
      setMetrics(data);
      
      if (data.cpu !== null && data.memory !== null) {
        setHistory(prev => {
          const newHistory = [...prev, {
            timestamp: Date.now(),
            cpu: data.cpu,
            memory: data.memory
          }];
          return newHistory.slice(-60);
        });
      }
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
      if (activeTab === 'logs') {
        setTimeout(() => {
          logsEndRef.current?.scrollIntoView({ behavior: 'smooth' });
        }, 100);
      }
    });
    
    es.addEventListener('network', (e) => {
      const { data } = JSON.parse(e.data);
      if (data?.interfaces) {
        setNetwork(data.interfaces);
      }
    });
    
    es.addEventListener('agentLogs', (e) => {
      const { data } = JSON.parse(e.data);
      if (data?.logs) {
        setAgentLogs(data.logs);
      }
    });
    
    es.addEventListener('heartbeat', (e) => {
      const data = JSON.parse(e.data);
      setLastHeartbeat(data.ts);
    });
    
    es.addEventListener('disconnected', () => {
      setConnected(false);
    });
  };

  useEffect(() => {
    if (paused) return;
    connect();
    
    return () => {
      if (eventSourceRef.current) {
        eventSourceRef.current.close();
      }
      if (reconnectTimeoutRef.current) {
        clearTimeout(reconnectTimeoutRef.current);
      }
    };
  }, [nodeId, paused]);

  const togglePause = () => {
    if (!paused && eventSourceRef.current) {
      eventSourceRef.current.close();
    }
    if (reconnectTimeoutRef.current) {
      clearTimeout(reconnectTimeoutRef.current);
    }
    setPaused(!paused);
    if (paused) {
      setReconnectCount(0);
      connect();
    }
  };

  const manualReconnect = () => {
    setReconnectCount(0);
    connect();
  };

  const clearLogs = () => setLogs([]);

  const Sparkline = ({ data, color }: { data: number[], color: string }) => {
    if (data.length < 2) return null;
    const max = Math.max(...data, 100);
    const width = 200;
    const height = 40;
    
    const points = data.map((v, i) => {
      const x = (i / (data.length - 1)) * width;
      const y = height - (v / max) * height;
      return `${x},${y}`;
    }).join(' ');
    
    return (
      <svg width={width} height={height} className="inline-block">
        <polyline points={points} fill="none" stroke={color} strokeWidth="2" />
      </svg>
    );
  };

  const getLevelBadge = (level: number, levelName: string | null) => {
    const name = levelName || `Level ${level}`;
    if (level <= 2) return <Badge variant="destructive">{name}</Badge>;
    if (level === 3) return <Badge className="bg-yellow-500">{name}</Badge>;
    return <Badge variant="outline">{name}</Badge>;
  };

  const filteredLogs = logs.filter(log => {
    if (!logFilter) return true;
    const search = logFilter.toLowerCase();
    return (
      log.message?.toLowerCase().includes(search) ||
      log.source?.toLowerCase().includes(search) ||
      log.logName.toLowerCase().includes(search)
    );
  });

  return (
    <main className="min-h-screen bg-background p-8">
      <div className="max-w-7xl mx-auto">
<div className="flex items-center justify-between mb-6">
          <div className="flex items-center gap-4">
            <h1 className="text-3xl font-bold"><Radio className="mr-2 inline size-7 align-text-bottom text-red-500" aria-hidden="true" />{t("nodeTools.livePage.title")}</h1>
            <Badge 
              variant={connected ? "default" : connecting ? "outline" : "destructive"} 
              className={connected ? "bg-green-500" : connecting ? "border-yellow-500 text-yellow-500" : ""}
            >
              {connected ? <><ColorDot className="bg-white" />{t("nodeTools.connected")}</>
                : connecting ? <><Loader2 className="animate-spin" aria-hidden="true" />{t("nodeTools.connecting")}</>
                : <><ColorDot className="border border-current bg-transparent" />{t("nodeTools.disconnected")}</>}
            </Badge>
            {lastHeartbeat > 0 && (
              <span className="text-sm text-muted-foreground">
                {t("nodeTools.livePage.lastHeartbeat", { time: formatTime(lastHeartbeat) })}
              </span>
            )}
          </div>
          <div className="flex gap-2">
            <Button variant={paused ? "default" : "outline"} onClick={togglePause}>
              {paused ? <><Play aria-hidden="true" />{t("nodeTools.resume")}</> : <><Pause aria-hidden="true" />{t("nodeTools.pause")}</>}
            </Button>
            <Link href={`/nodes/${nodeId}`}>
              <Button variant="outline">← {t("nodeTools.backToNode")}</Button>
            </Link>
          </div>
        </div>

        {error && (
          <div className="mb-4 p-4 bg-red-500/10 border border-red-500 rounded-lg text-red-500 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <span><AlertTriangle className={INLINE_ICON} aria-hidden="true" />{error}</span>
              {reconnectCount > 0 && (
                <Badge variant="outline" className="text-red-500 border-red-500">
                  {t("nodeTools.livePage.retry", { count: reconnectCount })}
                </Badge>
              )}
            </div>
            <Button variant="outline" size="sm" onClick={manualReconnect} className="border-red-500 text-red-500">
              <RefreshCw aria-hidden="true" />{t("nodeTools.livePage.reconnectNow")}
            </Button>
          </div>
        )}

        {connecting && !connected && !error && (
          <div className="mb-4 p-4 bg-yellow-500/10 border border-yellow-500 rounded-lg text-yellow-500">
            <Loader2 className="mr-1.5 inline size-4 animate-spin align-text-bottom" aria-hidden="true" />{t("nodeTools.livePage.connectingStream")}
          </div>
        )}

        {/* The agent sends processes and event logs only while someone watches: the server wakes it when the
            stream opens, the first full data follows within seconds */}
        {connected && processes.length === 0 && (
          <div className="mb-4 p-3 border rounded-lg text-sm text-muted-foreground" data-testid="live-waking">
            <Loader2 className="mr-1.5 inline size-4 animate-spin align-text-bottom" aria-hidden="true" />{t("nodeTools.livePage.waking")}
          </div>
        )}

        {/* Tab Navigation */}
        <div className="flex gap-1 mb-6 border-b">
          {(['overview', 'logs', 'processes', 'performance', 'network', 'agentLogs', 'screen'] as const).map(tab => (
            <button
              key={tab}
              onClick={() => setActiveTab(tab)}
              className={`px-4 py-2 font-medium border-b-2 transition-colors ${
                activeTab === tab 
                  ? 'border-primary text-primary' 
                  : 'border-transparent text-muted-foreground hover:text-foreground'
              }`}
            >
              {tab === 'overview' && <><BarChart3 className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.tabs.overview")}</>}
              {tab === 'logs' && <><ScrollText className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.tabs.logs", { count: logs.length })}</>}
              {tab === 'processes' && <><Cog className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.tabs.processes", { count: processes.length })}</>}
              {tab === 'performance' && <><TrendingUp className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.tabs.performance")}</>}
              {tab === 'network' && <><Network className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.tabs.network", { count: network.length })}</>}
              {tab === 'agentLogs' && <><Bot className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.tabs.agent", { count: agentLogs.length })}</>}
              {tab === 'screen' && <><Monitor className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.tabs.screen")}</>}
            </button>
          ))}
        </div>

        {/* Overview Tab */}
        {activeTab === 'overview' && (
          <>
            <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4 mb-6">
              <Card>
                <CardHeader className="pb-2">
                  <CardDescription>{t("nodeTools.cpuUsage")}</CardDescription>
                  <CardTitle className="text-3xl">
                    {metrics && metrics.cpu !== null ? `${metrics.cpu.toFixed(1)}%` : '-'}
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  <Sparkline data={history.map(h => h.cpu)} color="#3b82f6" />
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="pb-2">
                  <CardDescription>{t("nodeTools.memoryUsage")}</CardDescription>
                  <CardTitle className="text-3xl">
                    {metrics && metrics.memory !== null ? `${metrics.memory.toFixed(1)}%` : '-'}
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  <Sparkline data={history.map(h => h.memory)} color="#10b981" />
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="pb-2">
                  <CardDescription>{t("nodeTools.diskUsage")}</CardDescription>
                  <CardTitle className="text-3xl">
                    {metrics && metrics.disk !== null ? `${metrics.disk.toFixed(1)}%` : '-'}
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  <div className="w-full h-2 bg-secondary rounded-full overflow-hidden">
                    <div 
                      className={`h-full ${(metrics?.disk ?? 0) > 90 ? 'bg-red-500' : (metrics?.disk ?? 0) > 70 ? 'bg-yellow-500' : 'bg-green-500'}`}
                      style={{ width: `${metrics?.disk ?? 0}%` }}
                    />
                  </div>
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="pb-2">
                  <CardDescription>{t("nodeTools.network")}</CardDescription>
                  <CardTitle className="text-xl">
                    ↓ {metrics && metrics.netIn !== null ? `${metrics.netIn.toFixed(1)} MB` : '-'} 
                    <span className="mx-2">|</span>
                    ↑ {metrics && metrics.netOut !== null ? `${metrics.netOut.toFixed(1)} MB` : '-'}
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  <span className="text-sm text-muted-foreground">{t("nodeTools.livePage.totalTransferred")}</span>
                </CardContent>
              </Card>
            </div>

            {/* Recent Activity Summary */}
            <div className="grid gap-4 md:grid-cols-2">
              <Card>
                <CardHeader>
                  <CardTitle className="text-lg"><ScrollText className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.livePage.recentLogs")}</CardTitle>
                </CardHeader>
                <CardContent className="max-h-[200px] overflow-y-auto">
                  {logs.slice(-5).map(log => (
                    <div key={log.id} className="text-sm py-1 border-b last:border-0">
                      <span className="text-muted-foreground">
                        {log.timestamp ? formatTime(log.timestamp) : '-'}
                      </span>
                      {' '}
                      {getLevelBadge(log.level, log.levelName)}
                      {' '}
                      <span className="font-mono">{log.source}</span>
                    </div>
                  ))}
                  {logs.length === 0 && <p className="text-muted-foreground">{t("nodeTools.livePage.noLogsYet")}</p>}
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle className="text-lg"><Cog className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.topProcesses")}</CardTitle>
                </CardHeader>
                <CardContent className="max-h-[200px] overflow-y-auto">
                  {processes.slice(0, 5).map((proc, i) => (
                    <div key={`${proc.pid}-${i}`} className="text-sm py-1 border-b last:border-0 flex justify-between">
                      <span className="font-medium truncate">{proc.name}</span>
                      <span className={proc.cpu && proc.cpu > 50 ? 'text-red-500 font-bold' : 'text-muted-foreground'}>
                        {proc.cpu !== null ? `${proc.cpu.toFixed(1)}%` : '-'}
                      </span>
                    </div>
                  ))}
                  {processes.length === 0 && <p className="text-muted-foreground">{t("nodeTools.livePage.noProcessesYet")}</p>}
                </CardContent>
              </Card>
            </div>
          </>
        )}

        {/* Logs Tab */}
        {activeTab === 'logs' && (
          <Card>
            <CardHeader>
              <div className="flex items-center justify-between">
                <CardTitle><ScrollText className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.livePage.eventLogs")}</CardTitle>
                <div className="flex gap-2">
                  <Input 
                    placeholder={t("nodeTools.filterLogs")}
                    value={logFilter}
                    onChange={(e) => setLogFilter(e.target.value)}
                    className="w-64"
                  />
                  <Button variant="outline" size="sm" onClick={clearLogs}>{t("nodeTools.clear")}</Button>
                </div>
              </div>
              <CardDescription>{t("nodeTools.livePage.logsCount", { count: filteredLogs.length })}</CardDescription>
            </CardHeader>
            <CardContent>
              <div className="h-[500px] overflow-y-auto font-mono text-sm bg-black/5 dark:bg-card/5 rounded p-2">
                {filteredLogs.map(log => (
                  <div key={log.id} className="py-1 border-b border-border/30 hover:bg-accent/50">
                    <span className="text-muted-foreground">
                      {log.timestamp ? formatTime(log.timestamp) : '--:--:--'}
                    </span>
                    {' '}
                    {getLevelBadge(log.level, log.levelName)}
                    {' '}
                    <span className="text-blue-500">[{log.logName}]</span>
                    {' '}
                    <span className="text-purple-500">{log.source}</span>
                    {': '}
                    <span className="text-foreground">{log.message || t("nodeTools.noMessage")}</span>
                  </div>
                ))}
                <div ref={logsEndRef} />
                {filteredLogs.length === 0 && (
                  <p className="text-muted-foreground text-center py-8">
                    {logs.length === 0 ? t("nodeTools.livePage.waitingForLogs") : t("nodeTools.livePage.noLogsMatch")}
                  </p>
                )}
              </div>
            </CardContent>
          </Card>
        )}

        {/* Processes Tab */}
        {activeTab === 'processes' && (
          <Card>
            <CardHeader>
              <CardTitle><Cog className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.runningProcesses")}</CardTitle>
              <CardDescription>{t("nodeTools.livePage.topByCpu", { count: processes.length })}</CardDescription>
            </CardHeader>
            <CardContent>
              {processes.length > 0 ? (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t("nodeTools.col.process")}</TableHead>
                      <TableHead className="text-right">PID</TableHead>{/* i18n-ignore */}
                      <TableHead className="text-right">CPU %</TableHead>{/* i18n-ignore */}
                      <TableHead className="text-right">{t("nodeTools.col.memory")}</TableHead>
                      <TableHead>{t("nodeTools.col.user")}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {processes.map((proc, i) => (
                      <TableRow key={`${proc.pid}-${i}`}>
                        <TableCell className="font-medium">{proc.name}</TableCell>
                        <TableCell className="text-right font-mono">{proc.pid}</TableCell>
                        <TableCell className="text-right">
                          <span className={proc.cpu && proc.cpu > 50 ? 'text-red-500 font-bold' : ''}>
                            {proc.cpu !== null ? `${proc.cpu.toFixed(1)}%` : '-'}
                          </span>
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {proc.memoryMb !== null ? `${proc.memoryMb.toFixed(0)} MB` : '-'}
                        </TableCell>
                        <TableCell className="text-muted-foreground">{proc.user || '-'}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              ) : (
                <div className="text-center py-8 text-muted-foreground">
                  {connected ? t("nodeTools.livePage.loadingProcesses") : t("nodeTools.livePage.connectForProcesses")}
                </div>
              )}
            </CardContent>
          </Card>
        )}

        {/* Performance Tab */}
        {activeTab === 'performance' && (
          <PerformanceChart nodeId={nodeId} />
        )}

        {/* Network Tab */}
        {activeTab === 'network' && (
          <Card>
            <CardHeader>
              <CardTitle><Network className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.networkInterfaces")}</CardTitle>
              <CardDescription>
                {network.length > 0 ? t("nodeTools.livePage.interfaces", { count: network.length }) : t("nodeTools.waitingForData")}
              </CardDescription>
            </CardHeader>
            <CardContent>
              {network.length > 0 ? (
                <div className="grid gap-4 md:grid-cols-2">
                  {network.map((iface, i) => (
                    <Card key={i} className={!iface.linkUp ? 'opacity-50 border-red-500' : ''}>
                      <CardHeader className="pb-2">
                        <div className="flex items-center justify-between">
                          <CardTitle className="text-lg">{iface.name}</CardTitle>
                          <Badge variant={iface.linkUp ? "default" : "destructive"} className={iface.linkUp ? "bg-green-500" : ""}>
                            {iface.linkUp ? <><ColorDot className="bg-white" />{t("nodeTools.linkUp")}</>
                              : <><ColorDot className="bg-white" />{t("nodeTools.linkDown")}</>}
                          </Badge>
                        </div>
                        <CardDescription className="text-xs truncate">{iface.description}</CardDescription>
                      </CardHeader>
                      <CardContent>
                        <div className="grid grid-cols-2 gap-4 text-sm">
                          <div>
                            <span className="text-muted-foreground">{t("nodeTools.speed")}</span>
                            <div className="font-mono">{iface.speedMbps > 0 ? `${iface.speedMbps} Mbps` : '-'}</div>{/* i18n-ignore */}
                          </div>
                          <div>
                            <span className="text-muted-foreground">{t("nodeTools.total")}</span>
                            <div className="font-mono">
                              ↓{iface.rxTotalMb.toFixed(0)}MB ↑{iface.txTotalMb.toFixed(0)}MB
                            </div>
                          </div>
                          <div>
                            <span className="text-green-500">↓ {t("nodeTools.download")}</span>
                            <div className="font-mono text-lg font-bold">
                              {formatBytesPerSec(iface.rxBytesPerSec)}
                            </div>
                          </div>
                          <div>
                            <span className="text-blue-500">↑ {t("nodeTools.upload")}</span>
                            <div className="font-mono text-lg font-bold">
                              {formatBytesPerSec(iface.txBytesPerSec)}
                            </div>
                          </div>
                        </div>
                      </CardContent>
                    </Card>
                  ))}
                </div>
              ) : (
                <div className="text-center py-8 text-muted-foreground">
                  {connected ? t("nodeTools.livePage.waitingForNetwork") : t("nodeTools.livePage.connectForNetwork")}
                </div>
              )}
            </CardContent>
          </Card>
        )}

        {/* Agent Logs Tab */}
        {activeTab === 'agentLogs' && (
          <Card>
            <CardHeader>
              <div className="flex items-center justify-between">
                <div>
                  <CardTitle><Bot className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.livePage.agentServiceLogs")}</CardTitle>
                  <CardDescription>{t("nodeTools.livePage.agentServiceLogsDescription")}</CardDescription>
                </div>
                <span className="text-sm text-muted-foreground">{t("nodeTools.livePage.entries", { count: agentLogs.length })}</span>
              </div>
            </CardHeader>
            <CardContent>
              {agentLogs.length > 0 ? (
                <div className="space-y-2 font-mono text-sm max-h-[600px] overflow-y-auto">
                  {agentLogs.map((log, i) => (
                    <div key={i} className="flex gap-2 p-2 rounded hover:bg-muted/50 border-b border-muted">
                      <span className="text-muted-foreground whitespace-nowrap">
                        {formatTime(log.timestamp)}
                      </span>
                      <Badge 
                        variant={log.level === 'Error' ? 'destructive' : log.level === 'Warning' ? 'secondary' : 'outline'}
                        className={`min-w-[80px] justify-center ${
                          log.level === 'Information' ? 'bg-blue-500/20 text-blue-400' :
                          log.level === 'Warning' ? 'bg-yellow-500/20 text-yellow-400' :
                          log.level === 'Error' ? 'bg-red-500/20 text-red-400' : ''
                        }`}
                      >
                        {log.level}
                      </Badge>
                      <span className="text-muted-foreground">[{log.source}]</span>
                      <span className="flex-1 break-all">{log.message}</span>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="text-center py-8 text-muted-foreground">
                  {connected ? t("nodeTools.livePage.waitingForAgentLogs") : t("nodeTools.livePage.connectForAgentLogs")}
                </div>
              )}
            </CardContent>
          </Card>
        )}

        {/* Screen Mirroring Tab */}
        {activeTab === 'screen' && (
          <Card>
            <CardHeader>
              <div className="flex items-center justify-between">
                <div>
                  <CardTitle><Monitor className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.livePage.remoteScreen")}</CardTitle>
                  <CardDescription>{t("nodeTools.livePage.remoteScreenDescription")}</CardDescription>
                </div>
                <div className="flex items-center gap-4">
                  <div className="flex items-center gap-2">
                    <span className="text-sm text-muted-foreground">{t("nodeTools.quality")}:</span>
                    <select 
                      value={screenQuality}
                      onChange={(e) => setScreenQuality(Number(e.target.value))}
                      className="border rounded px-2 py-1 text-sm"
                      disabled={screenActive}
                    >
                      <option value={30}>{t("nodeTools.qualityLow")} (30%)</option>
                      <option value={50}>{t("nodeTools.qualityMedium")} (50%)</option>
                      <option value={70}>{t("nodeTools.qualityHigh")} (70%)</option>
                      <option value={90}>{t("nodeTools.qualityBest")} (90%)</option>
                    </select>
                  </div>
                  <Button
                    onClick={async () => {
                      if (screenActive) {
                        // Stop streaming
                        setScreenActive(false);
                        if (screenIntervalRef.current) {
                          clearInterval(screenIntervalRef.current);
                          screenIntervalRef.current = null;
                        }
                        // Stop session on server
                        try {
                          const token = localStorage.getItem('token');
                          await apiClient.post(`/screen/stop/${nodeId}`, {}, { showErrorToast: false });
                        } catch (e) {}
                      } else {
                        // Start streaming
                        setScreenActive(true);
                        setScreenImage(null);
                        
                        try {
                          const token = localStorage.getItem('token');
                          // Start session
                          const data = await apiClient.post<{ sessionId: string }>(`/screen/start/${nodeId}`, { quality: screenQuality }, { showErrorToast: false });
                          
                          if (data) {
                            
                            // Poll for frames
                            screenIntervalRef.current = setInterval(async () => {
                              try {
                                const frameRes = await apiClient.get<{ sessionId: string; blob: () => Promise<Blob> }>(`/screen/frame/${data.sessionId}`, { showErrorToast: false }) as any;
                                if (frameRes) {
                                  const blob = await frameRes.blob();
                                  if (blob.size > 0) {
                                    const url = URL.createObjectURL(blob);
                                    setScreenImage(prev => {
                                      if (prev) URL.revokeObjectURL(prev);
                                      return url;
                                    });
                                  }
                                }
                              } catch (e) {}
                            }, 1000);
                          }
                        } catch (e) {
                          console.error('Failed to start screen:', e);
                          setScreenActive(false);
                        }
                      }
                    }}
                    variant={screenActive ? 'destructive' : 'default'}
                  >
                    {screenActive ? <><Square aria-hidden="true" />{t("nodeTools.stop")}</> : <><Play aria-hidden="true" />{t("nodeTools.startViewing")}</>}
                  </Button>
                </div>
              </div>
            </CardHeader>
            <CardContent>
              <div className="bg-black rounded-lg overflow-hidden min-h-[400px] flex items-center justify-center">
                {screenImage ? (
                  <img 
                    src={screenImage} 
                    alt={t("nodeTools.livePage.remoteScreen")}
                    className="max-w-full max-h-[70vh] object-contain"
                  />
                ) : (
                  <div className="text-center text-muted-foreground py-16">
                    {screenActive ? (
                      <div className="flex flex-col items-center gap-4">
                        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-white"></div>
                        <p>{t("nodeTools.livePage.waitingForScreen")}</p>
                        <p className="text-sm text-muted-foreground">{t("nodeTools.livePage.screenCaptureHint")}</p>
                      </div>
                    ) : (
                      <div className="flex flex-col items-center gap-4">
                        <svg className="w-16 h-16 text-muted-foreground" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M9.75 17L9 20l-1 1h8l-1-1-.75-3M3 13h18M5 17h14a2 2 0 002-2V5a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z" />
                        </svg>
                        <p>{t("nodeTools.livePage.clickStartViewing")}</p>
                        <p className="text-sm text-muted-foreground">
                          {t("nodeTools.livePage.screenRequires")}
                        </p>
                      </div>
                    )}
                  </div>
                )}
              </div>
              <div className="mt-4 text-sm text-muted-foreground">
                <p><AlertTriangle className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.livePage.screenMirroringRequires")}</p>
                <ul className="list-disc list-inside ml-2">
                  <li><strong>Windows:</strong> {t("nodeTools.livePage.screenRequiresWindows")}</li>{/* i18n-ignore */}
                  <li><strong>Linux:</strong> {t("nodeTools.livePage.screenRequiresLinux")}</li>{/* i18n-ignore */}
                </ul>
              </div>
            </CardContent>
          </Card>
        )}
      </div>
    </main>
  );
}

// Helper to format bytes/sec
function formatBytesPerSec(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB/s`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB/s`;
  return `${bytes.toFixed(0)} B/s`;
}

// Separate component for Performance Charts
function PerformanceChart({ nodeId }: { nodeId: string }) {
  const { t } = useI18n();
  const [historyData, setHistoryData] = useState<Array<{
    timestamp: string;
    cpu: number | null;
    memory: number | null;
    disk: number | null;
  }>>([]);
  const [loading, setLoading] = useState(true);
  const [hours, setHours] = useState(24);
  const [interval, setInterval] = useState('5m');

  

  useEffect(() => {
    fetchHistory();
  }, [nodeId, hours, interval]);

  const fetchHistory = async () => {
    setLoading(true);
    try {
      const token = localStorage.getItem('token');
      const data = await fetch(
        `${API_BASE}/nodes/${nodeId}/metrics/history?hours=${hours}&interval=${interval}`,
        { headers: { Authorization: `Bearer ${token}` } }
      );
      if (data) {
        const json = await data.json() as { data: any };
        setHistoryData(json.data);
      }
    } catch (err) {
      console.error('Failed to fetch history:', err);
    }
    setLoading(false);
  };

  // Simple line chart using SVG
  const LineChart = ({ data, dataKey, color, label }: { 
    data: typeof historyData, 
    dataKey: 'cpu' | 'memory' | 'disk',
    color: string,
    label: string 
  }) => {
    const values = data.map(d => d[dataKey]).filter((v): v is number => v !== null);
    if (values.length < 2) return <div className="text-muted-foreground text-center py-8">{t("nodeTools.livePage.notEnoughData")}</div>;
    
    const max = Math.max(...values, 100);
    const min = 0;
    const width = 800;
    const height = 200;
    const padding = 40;
    
    const points = data.map((d, i) => {
      const v = d[dataKey];
      if (v === null) return null;
      const x = padding + (i / (data.length - 1)) * (width - padding * 2);
      const y = height - padding - ((v - min) / (max - min)) * (height - padding * 2);
      return { x, y, value: v, time: d.timestamp };
    }).filter(Boolean) as Array<{ x: number; y: number; value: number; time: string }>;
    
    const pathD = points.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x} ${p.y}`).join(' ');
    
    // Area fill
    const areaD = pathD + ` L ${points[points.length - 1].x} ${height - padding} L ${points[0].x} ${height - padding} Z`;
    
    return (
      <div className="relative">
        <div className="text-sm font-medium mb-2">{label}</div>
        <svg width="100%" height={height} viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="xMidYMid meet">
          {/* Grid lines */}
          {[0, 25, 50, 75, 100].map(v => {
            const y = height - padding - (v / 100) * (height - padding * 2);
            return (
              <g key={v}>
                <line x1={padding} y1={y} x2={width - padding} y2={y} stroke="#333" strokeDasharray="2,2" opacity={0.3} />
                <text x={padding - 5} y={y + 4} textAnchor="end" fontSize="10" fill="#888">{v}%</text>
              </g>
            );
          })}
          
          {/* Area */}
          <path d={areaD} fill={color} opacity={0.1} />
          
          {/* Line */}
          <path d={pathD} fill="none" stroke={color} strokeWidth="2" />
          
          {/* Current value */}
          {points.length > 0 && (
            <text x={width - padding} y={20} textAnchor="end" fontSize="14" fontWeight="bold" fill={color}>
              {points[points.length - 1].value.toFixed(1)}%
            </text>
          )}
        </svg>
      </div>
    );
  };

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center justify-between">
          <CardTitle><TrendingUp className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.livePage.performanceHistory")}</CardTitle>
          <div className="flex gap-2">
            <select 
              value={hours} 
              onChange={(e) => setHours(Number(e.target.value))}
              className="px-2 py-1 border rounded text-sm bg-background"
            >
              <option value={1}>{t("nodeTools.livePage.last1h")}</option>
              <option value={6}>{t("nodeTools.livePage.last6h")}</option>
              <option value={24}>{t("nodeTools.livePage.last24h")}</option>
              <option value={72}>{t("nodeTools.livePage.last3d")}</option>
              <option value={168}>{t("nodeTools.livePage.last7d")}</option>
            </select>
            <select 
              value={interval} 
              onChange={(e) => setInterval(e.target.value)}
              className="px-2 py-1 border rounded text-sm bg-background"
            >
              <option value="1m">1 min</option>{/* i18n-ignore */}
              <option value="5m">5 min</option>{/* i18n-ignore */}
              <option value="15m">15 min</option>{/* i18n-ignore */}
              <option value="1h">{t("nodeTools.livePage.oneHour")}</option>
            </select>
            <Button variant="outline" size="sm" onClick={fetchHistory}>
              <RefreshCw aria-hidden="true" />{t("common.refresh")}
            </Button>
          </div>
        </div>
        <CardDescription>
          {loading ? t("common.loading") : t("nodeTools.livePage.dataPoints", { count: historyData.length })}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        {loading ? (
          <div className="text-center py-12 text-muted-foreground">{t("nodeTools.loadingHistory")}</div>
        ) : historyData.length === 0 ? (
          <div className="text-center py-12 text-muted-foreground">{t("nodeTools.livePage.noHistory")}</div>
        ) : (
          <>
            <LineChart data={historyData} dataKey="cpu" color="#3b82f6" label={t("nodeTools.cpuUsage")} />
            <LineChart data={historyData} dataKey="memory" color="#10b981" label={t("nodeTools.memoryUsage")} />
            <LineChart data={historyData} dataKey="disk" color="#f59e0b" label={t("nodeTools.diskUsage")} />
          </>
        )}
      </CardContent>
    </Card>
  );
}
