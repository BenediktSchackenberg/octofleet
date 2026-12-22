"use client";

import { useTabParam } from "@/hooks/useTabParam";
import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { toast } from "sonner";
import {
  BarChart3,
  Calendar,
  Clock,
  Download,
  FileText,
  Mail,
  Play,
  RefreshCw,
  TrendingUp,
} from "lucide-react";

import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { ExecutiveDashboard, type ExecutiveDashboardData } from "@/components/reports/executive-dashboard";
import { getAuthHeader } from "@/lib/auth-context";
import { API_BASE } from "@/lib/api-config";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDateTime } from "@/lib/format";
import { SearchInput } from "@/components/ui/search-input";
import { BusyButton } from "@/components/ui/busy-button";

type TabKey = "dashboard" | "catalog" | "schedules" | "history";

interface Report {
  id: string;
  slug: string;
  name: string;
  description: string;
  category: string;
  outputFormats: string[];
  parameters: Array<{ name: string; label?: string; type?: string; default?: string }>;
}

interface Execution {
  id: string;
  reportId: string;
  reportName?: string;
  status: string;
  outputFormat: string;
  fileSizeBytes: number | null;
  startedAt: string | null;
  completedAt: string | null;
  createdAt: string;
}

interface Schedule {
  id: string;
  reportId: string;
  reportName?: string;
  cronExpression: string;
  deliveryMethod: string;
  outputFormat: string;
  enabled: boolean;
  lastRunAt: string | null;
  nextRunAt: string | null;
  deliveryConfig?: Record<string, string>;
}

interface Delivery {
  id: string;
  deliveredAt: string;
  deliveryStatus: string;
  errorMessage?: string | null;
  executionStatus?: string;
}

// Labels: reportsPage.tabs.<id>
const TABS: Array<{ id: TabKey; icon: React.ReactNode }> = [
  { id: "dashboard", icon: <TrendingUp className="h-4 w-4" /> },
  { id: "catalog", icon: <FileText className="h-4 w-4" /> },
  { id: "schedules", icon: <Calendar className="h-4 w-4" /> },
  { id: "history", icon: <Clock className="h-4 w-4" /> },
];

// The catalog's categories as the server sends them; labels: reportsPage.categories.<name>
const CATEGORIES = ["All", "Fleet", "Security", "Compliance", "Operations", "Executive"];
const EXECUTION_STATES = ["completed", "running", "failed", "pending"];
const DELIVERY_METHODS = ["email", "download"];

const fmtDate = (value?: string | null) => (value ? formatDateTime(value) : "-");
const fmtBytes = (b?: number | null) => (!b ? "-" : b < 1024 ? `${b} B` : b < 1024 ** 2 ? `${(b / 1024).toFixed(1)} KB` : `${(b / 1024 ** 2).toFixed(1)} MB`);
// The presets of the schedule dialog; labels: reportsPage.cronHint.<name>
const CRON_PRESETS: Record<string, string> = { "0 8 * * *": "daily", "0 8 * * 1": "weekly", "0 8 1 * *": "monthly" };

export default function ReportsPage() {
  const { t } = useI18n();
  const categoryLabel = (c: string) => (CATEGORIES.includes(c) ? t(`reportsPage.categories.${c}`) : c);
  const stateLabel = (s: string) => (EXECUTION_STATES.includes(s) ? t(`reportsPage.states.${s}`) : s);
  const deliveryLabel = (m: string) => (DELIVERY_METHODS.includes(m) ? t(`reportsPage.delivery.${m}`) : m);
  const cronHint = (cron: string) => t(`reportsPage.cronHint.${CRON_PRESETS[cron] || "custom"}`);
  const [tab, setTab] = useTabParam<TabKey>("dashboard", ["dashboard", "catalog", "schedules", "history"]);
  const [loading, setLoading] = useState(true);
  const [dashboard, setDashboard] = useState<ExecutiveDashboardData | null>(null);
  const [reports, setReports] = useState<Report[]>([]);
  const [executions, setExecutions] = useState<Execution[]>([]);
  const [schedules, setSchedules] = useState<Schedule[]>([]);
  const [deliveries, setDeliveries] = useState<Record<string, Delivery[]>>({});

  const [selectedCategory, setSelectedCategory] = useState("All");
  const [search, setSearch] = useState("");

  const [runDialog, setRunDialog] = useState<Report | null>(null);
  const [runFormat, setRunFormat] = useState("csv");
  const [runParams, setRunParams] = useState<Record<string, string>>({});
  const [running, setRunning] = useState(false);

  const [scheduleDialog, setScheduleDialog] = useState(false);
  const [scheduleForm, setScheduleForm] = useState({
    reportId: "",
    name: "",
    cron: "0 8 * * *",
    outputFormat: "pdf",
    deliveryMethod: "email",
    email: "",
    enabled: true,
  });

  const [historyPage, setHistoryPage] = useState(1);
  const [historyStatus, setHistoryStatus] = useState("all");
  const [historyReport, setHistoryReport] = useState("all");

  const parseReport = (r: any): Report => ({
    ...r,
    parameters: typeof r.parameters === "string" ? (() => { try { return JSON.parse(r.parameters); } catch { return []; } })() : (r.parameters || []),
    outputFormats: typeof r.outputFormats === "string" ? (() => { try { return JSON.parse(r.outputFormats); } catch { return ["pdf", "csv"]; } })() : (r.outputFormats || ["pdf", "csv"]),
  });

  const loadAll = useCallback(async () => {
    const [dash, catalog, execs, sched] = await Promise.all([
      apiClient.get<ExecutiveDashboardData>("/reports/executive-dashboard"),
      apiClient.get<Report[]>("/reports/catalog", { camelCase: true }),
      apiClient.get<Execution[]>("/reports/executions", { camelCase: true }),
      apiClient.get<Schedule[]>("/reports/schedules", { camelCase: true }),
    ]);
    if (dash) setDashboard(dash);
    if (catalog) setReports(catalog.map(parseReport));
    if (execs) setExecutions(execs);
    if (sched) setSchedules(sched);
    setLoading(false);
  }, []);

  useEffect(() => {
    const run = async () => {
      await loadAll();
    };
    void run();
  }, [loadAll]);

  useEffect(() => {
    const timer = setInterval(async () => {
      const dash = await apiClient.get<ExecutiveDashboardData>("/reports/executive-dashboard", { showErrorToast: false });
      if (dash) setDashboard(dash);
    }, 60_000);
    return () => clearInterval(timer);
  }, []);

  const filteredReports = useMemo(() => {
    return reports.filter((r) => {
      const catOk = selectedCategory === "All" || r.category === selectedCategory;
      const s = search.toLowerCase();
      const searchOk = !s || r.name.toLowerCase().includes(s) || r.description?.toLowerCase().includes(s);
      return catOk && searchOk;
    });
  }, [reports, selectedCategory, search]);

  const openRun = (r: Report) => {
    setRunDialog(r);
    setRunFormat(r.outputFormats?.includes("pdf") ? "pdf" : "csv");
    setRunParams({});
  };

  const downloadFile = async (execId: string, fmt: string, name: string) => {
    try {
      const res = await fetch(`${API_BASE}/reports/executions/${execId}/download`, { headers: getAuthHeader() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${name.replace(/\s+/g, "-").toLowerCase()}.${fmt}`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    } catch (e) {
      toast.error(t("reportsPage.toast.downloadFailed"));
    }
  };

  const executeReport = async () => {
    if (!runDialog) return;
    setRunning(true);
    const created = await apiClient.post<{ id: string; status: string }>("/reports/execute", {
      slug: runDialog.slug,
      output_format: runFormat,
      parameters: runParams,
    });
    if (!created) {
      setRunning(false);
      return;
    }

    toast.info(t("reportsPage.toast.generating"));
    for (let i = 0; i < 20; i++) {
      await new Promise((r) => setTimeout(r, 1500));
      const exec = await apiClient.get<Execution>(`/reports/executions/${created.id}`, { camelCase: true, showErrorToast: false });
      if (!exec) continue;
      if (exec.status === "completed") {
        toast.success(t("reportsPage.toast.ready"));
        await downloadFile(exec.id, runFormat, runDialog.name);
        break;
      }
      if (exec.status === "failed") {
        toast.error(t("reportsPage.toast.failed"));
        break;
      }
    }

    setRunDialog(null);
    setRunning(false);
    const execs = await apiClient.get<Execution[]>("/reports/executions", { camelCase: true, showErrorToast: false });
    if (execs) setExecutions(execs);
  };

  const createSchedule = async () => {
    const body = {
      report_id: scheduleForm.reportId,
      name: scheduleForm.name || t("reportsPage.defaultScheduleName"),
      cron_expression: scheduleForm.cron,
      output_format: scheduleForm.outputFormat,
      delivery_method: scheduleForm.deliveryMethod,
      delivery_config: scheduleForm.deliveryMethod === "email" ? { email: scheduleForm.email } : {},
      enabled: scheduleForm.enabled,
      parameters: {},
    };
    const res = await apiClient.post("/reports/schedules", body);
    if (res) {
      toast.success(t("reportsPage.toast.scheduleCreated"));
      setScheduleDialog(false);
      const sched = await apiClient.get<Schedule[]>("/reports/schedules", { camelCase: true });
      if (sched) setSchedules(sched);
    }
  };

  const runNow = async (id: string) => {
    const ok = await apiClient.post(`/reports/schedules/${id}/run-now`, {});
    if (ok) toast.success(t("reportsPage.toast.runStarted"));
  };

  const toggleSchedule = async (s: Schedule) => {
    const updated = await apiClient.put<Schedule>(`/reports/schedules/${s.id}`, { enabled: !s.enabled }, { camelCase: true });
    if (updated) {
      setSchedules((prev) => prev.map((x) => (x.id === s.id ? updated : x)));
      toast.success(updated.enabled ? t("reportsPage.toast.scheduleEnabled") : t("reportsPage.toast.scheduleDisabled"));
    }
  };

  const loadDeliveries = async (id: string) => {
    const rows = await apiClient.get<Delivery[]>(`/reports/schedules/${id}/deliveries`, { camelCase: true, showErrorToast: false });
    if (rows) setDeliveries((prev) => ({ ...prev, [id]: rows }));
  };

  const historyFiltered = useMemo(() => {
    const out = executions.filter((e) => {
      if (historyStatus !== "all" && e.status !== historyStatus) return false;
      if (historyReport !== "all" && e.reportId !== historyReport) return false;
      return true;
    });
    return out;
  }, [executions, historyReport, historyStatus]);

  const paged = historyFiltered.slice((historyPage - 1) * 20, historyPage * 20);

  if (loading) {
    return <div className="grid grid-cols-1 md:grid-cols-3 gap-4">{Array.from({ length: 6 }).map((_, i) => <div key={i} className="h-32 rounded-xl bg-zinc-900 animate-pulse" />)}</div>;
  }

  return (
    <div className="p-6 space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2"><BarChart3 className="h-6 w-6" aria-hidden="true" /> {t("nav.reports")}</h1>
          <p className="text-muted-foreground">{t("executiveDashboard.pageSubtitle")}</p>
        </div>
        <BusyButton variant="outline" onAction={loadAll}><RefreshCw className="h-4 w-4 mr-2" aria-hidden="true" />{t("common.refresh")}</BusyButton>
      </div>

      <div className="flex flex-wrap gap-2">
        {TABS.map((tb) => (
          <Button key={tb.id} variant={tab === tb.id ? "default" : "outline"} onClick={() => setTab(tb.id)}>
            {tb.icon}<span className="ml-2">{t(`reportsPage.tabs.${tb.id}`)}</span>
          </Button>
        ))}
      </div>

      <AnimatePresence mode="wait">
        <motion.div key={tab} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }} transition={{ duration: 0.2 }}>
          {tab === "dashboard" && dashboard && <ExecutiveDashboard data={dashboard} />}

          {tab === "catalog" && (
            <div className="space-y-4">
              <div className="flex flex-wrap gap-2">
                {CATEGORIES.map((c) => <Button key={c} variant={selectedCategory === c ? "default" : "outline"} onClick={() => setSelectedCategory(c)}>{categoryLabel(c)}</Button>)}
                <SearchInput value={search} onChange={setSearch} label={t("common.search")} className="max-w-sm" testId="reports-search" />
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
                {filteredReports.map((r) => (
                  <Card key={r.id}>
                    <CardHeader>
                      <CardTitle className="text-base">{r.name}</CardTitle>
                      <CardDescription>{r.description}</CardDescription>
                    </CardHeader>
                    <CardContent>
                      <div className="flex items-center justify-between">
                        <Badge>{categoryLabel(r.category)}</Badge>
                        <div className="flex gap-1">{r.outputFormats?.map((f) => <Badge key={f} variant="outline">{f.toUpperCase()}</Badge>)}</div>
                      </div>
                      <div className="flex gap-2 mt-3">
                        <Button className="flex-1" onClick={() => openRun(r)}><Play className="h-4 w-4 mr-2" />{t("reportsPage.generate")}</Button>
                        <Button variant="outline" className="flex-1" onClick={() => { setScheduleDialog(true); setScheduleForm((x) => ({ ...x, reportId: r.id, outputFormat: r.outputFormats?.[0] || "pdf", name: t("reportsPage.scheduleNameFor", { name: r.name }) })); }}><Calendar className="h-4 w-4 mr-2" />{t("reportsPage.schedule")}</Button>
                      </div>
                    </CardContent>
                  </Card>
                ))}
              </div>
            </div>
          )}

          {tab === "schedules" && (
            <div className="space-y-4">
              <div className="flex justify-end"><Button onClick={() => setScheduleDialog(true)}><Calendar className="h-4 w-4 mr-2" />{t("reportsPage.newSchedule")}</Button></div>
              <Card>
                <CardContent className="p-0">
                  <Table>
                    <TableHeader><TableRow><TableHead>{t("reportsPage.col.report")}</TableHead><TableHead>{t("reportsPage.col.cron")}</TableHead><TableHead>{t("reportsPage.col.delivery")}</TableHead><TableHead>{t("reportsPage.col.lastRun")}</TableHead><TableHead>{t("reportsPage.col.nextRun")}</TableHead><TableHead>{t("reportsPage.col.enabled")}</TableHead><TableHead /></TableRow></TableHeader>
                    <TableBody>
                      {schedules.map((s) => (
                        <Fragment key={s.id}>
                          <TableRow>
                            <TableCell>{s.reportName || s.reportId}</TableCell>
                            <TableCell><code>{s.cronExpression}</code><div className="text-xs text-zinc-400">{cronHint(s.cronExpression)}</div></TableCell>
                            <TableCell className="flex items-center gap-1">{s.deliveryMethod === "email" && <Mail className="h-3 w-3" />}{deliveryLabel(s.deliveryMethod)}</TableCell>
                            <TableCell>{fmtDate(s.lastRunAt)}</TableCell>
                            <TableCell>{fmtDate(s.nextRunAt)}</TableCell>
                            <TableCell><input type="checkbox" aria-label={t("reportsPage.col.enabled")} checked={s.enabled} onChange={() => toggleSchedule(s)} /></TableCell>
                            <TableCell className="space-x-2">
                              <BusyButton size="sm" variant="outline" onAction={() => runNow(s.id)}>{t("reportsPage.runNow")}</BusyButton>
                              <BusyButton size="sm" variant="ghost" onAction={() => loadDeliveries(s.id)}>{t("reportsPage.deliveries")}</BusyButton>
                            </TableCell>
                          </TableRow>
                          {deliveries[s.id]?.length ? (
                            <TableRow key={`${s.id}-deliveries`}>
                              <TableCell colSpan={7}>
                                <div className="space-y-1 text-sm">
                                  {deliveries[s.id].slice(0, 10).map((d) => (
                                    <div key={d.id} className="flex justify-between border-b border-zinc-800 py-1">
                                      <span>{fmtDate(d.deliveredAt)}</span>
                                      <span>{stateLabel(d.deliveryStatus)}</span>
                                      <span className="text-zinc-400">{d.executionStatus ? stateLabel(d.executionStatus) : ""}</span>
                                      <span className="text-red-400">{d.errorMessage || ""}</span>
                                    </div>
                                  ))}
                                </div>
                              </TableCell>
                            </TableRow>
                          ) : null}
                        </Fragment>
                      ))}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </div>
          )}

          {tab === "history" && (
            <div className="space-y-4">
              <div className="flex flex-wrap gap-2">
                <Select value={historyStatus} onValueChange={setHistoryStatus}><SelectTrigger className="w-[160px]"><SelectValue /></SelectTrigger><SelectContent><SelectItem value="all">{t("reportsPage.allStates")}</SelectItem><SelectItem value="completed">{t("reportsPage.states.completed")}</SelectItem><SelectItem value="running">{t("reportsPage.states.running")}</SelectItem><SelectItem value="failed">{t("reportsPage.states.failed")}</SelectItem></SelectContent></Select>
                <Select value={historyReport} onValueChange={setHistoryReport}><SelectTrigger className="w-[220px]"><SelectValue /></SelectTrigger><SelectContent><SelectItem value="all">{t("reportsPage.allReports")}</SelectItem>{reports.map((r) => <SelectItem key={r.id} value={r.id}>{r.name}</SelectItem>)}</SelectContent></Select>
                <Button variant="outline" onClick={() => toast.info(t("reportsPage.toast.bulkDeleteSoon"))}>{t("reportsPage.bulkDelete")}</Button>
              </div>
              <Card><CardContent className="p-0"><Table><TableHeader><TableRow><TableHead>{t("reportsPage.col.report")}</TableHead><TableHead>{t("common.status")}</TableHead><TableHead>{t("reportsPage.col.format")}</TableHead><TableHead>{t("reportsPage.col.size")}</TableHead><TableHead>{t("reportsPage.col.generated")}</TableHead><TableHead /></TableRow></TableHeader><TableBody>{paged.map((e) => <TableRow key={e.id}><TableCell>{e.reportName || e.reportId}</TableCell><TableCell><Badge>{stateLabel(e.status)}</Badge></TableCell><TableCell>{e.outputFormat?.toUpperCase()}</TableCell><TableCell>{fmtBytes(e.fileSizeBytes)}</TableCell><TableCell>{fmtDate(e.createdAt)}</TableCell><TableCell>{e.status === "completed" ? <BusyButton size="sm" variant="outline" onAction={() => downloadFile(e.id, e.outputFormat || "pdf", e.reportName || "report")} aria-label={t("reportsPage.download")}><Download className="h-4 w-4" /></BusyButton> : null}</TableCell></TableRow>)}</TableBody></Table></CardContent></Card>
              <div className="flex justify-end gap-2"><Button variant="outline" disabled={historyPage <= 1} onClick={() => setHistoryPage((p) => p - 1)}>{t("common.previous")}</Button><Button variant="outline" disabled={historyPage * 20 >= historyFiltered.length} onClick={() => setHistoryPage((p) => p + 1)}>{t("common.next")}</Button></div>
            </div>
          )}
        </motion.div>
      </AnimatePresence>

      <Dialog open={!!runDialog} onOpenChange={(v) => !v && setRunDialog(null)}>
        <DialogContent>
          <DialogHeader><DialogTitle>{t("reportsPage.runTitle")}</DialogTitle><DialogDescription>{runDialog?.name}</DialogDescription></DialogHeader>
          <div className="space-y-3">
            <div><Label>{t("reportsPage.outputFormat")}</Label><Select value={runFormat} onValueChange={setRunFormat}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="pdf">PDF</SelectItem><SelectItem value="csv">CSV</SelectItem></SelectContent></Select></div>{/* i18n-ignore: file format names */}
            {runDialog?.parameters?.map((p) => (
              <div key={p.name}><Label>{p.label || p.name}</Label><Input value={runParams[p.name] || ""} onChange={(e) => setRunParams((prev) => ({ ...prev, [p.name]: e.target.value }))} /></div>
            ))}
          </div>
          <DialogFooter><Button variant="outline" onClick={() => setRunDialog(null)}>{t("common.cancel")}</Button><Button onClick={executeReport} disabled={running}><Play className="h-4 w-4 mr-2" />{t("reportsPage.generate")}</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={scheduleDialog} onOpenChange={setScheduleDialog}>
        <DialogContent>
          <DialogHeader><DialogTitle>{t("reportsPage.newSchedule")}</DialogTitle><DialogDescription>{t("reportsPage.newScheduleText")}</DialogDescription></DialogHeader>
          <div className="space-y-3">
            <div><Label>{t("reportsPage.col.report")}</Label><Select value={scheduleForm.reportId} onValueChange={(v) => setScheduleForm((s) => ({ ...s, reportId: v }))}><SelectTrigger><SelectValue placeholder={t("reportsPage.selectReport")} /></SelectTrigger><SelectContent>{reports.map((r) => <SelectItem value={r.id} key={r.id}>{r.name}</SelectItem>)}</SelectContent></Select></div>
            <div><Label>{t("common.name")}</Label><Input value={scheduleForm.name} onChange={(e) => setScheduleForm((s) => ({ ...s, name: e.target.value }))} /></div>
            <div><Label>{t("reportsPage.cronExpression")}</Label><Input value={scheduleForm.cron} onChange={(e) => setScheduleForm((s) => ({ ...s, cron: e.target.value }))} /></div>
            <div className="flex gap-2"><Button type="button" variant="outline" onClick={() => setScheduleForm((s) => ({ ...s, cron: "0 8 * * *" }))}>{t("reportsPage.daily")}</Button><Button type="button" variant="outline" onClick={() => setScheduleForm((s) => ({ ...s, cron: "0 8 * * 1" }))}>{t("reportsPage.weekly")}</Button><Button type="button" variant="outline" onClick={() => setScheduleForm((s) => ({ ...s, cron: "0 8 1 * *" }))}>{t("reportsPage.monthly")}</Button></div>
            <div><Label>{t("reportsPage.outputFormat")}</Label><Select value={scheduleForm.outputFormat} onValueChange={(v) => setScheduleForm((s) => ({ ...s, outputFormat: v }))}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="pdf">PDF</SelectItem><SelectItem value="csv">CSV</SelectItem></SelectContent></Select></div>{/* i18n-ignore: file format names */}
            <div><Label>{t("reportsPage.col.delivery")}</Label><Select value={scheduleForm.deliveryMethod} onValueChange={(v) => setScheduleForm((s) => ({ ...s, deliveryMethod: v }))}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="email">{t("reportsPage.delivery.email")}</SelectItem><SelectItem value="download">{t("reportsPage.delivery.download")}</SelectItem></SelectContent></Select></div>
            {scheduleForm.deliveryMethod === "email" && <div><Label>{t("reportsPage.emailAddress")}</Label><Input type="email" value={scheduleForm.email} onChange={(e) => setScheduleForm((s) => ({ ...s, email: e.target.value }))} /></div>}
          </div>
          <DialogFooter><Button variant="outline" onClick={() => setScheduleDialog(false)}>{t("common.cancel")}</Button><BusyButton onAction={createSchedule}>{t("common.create")}</BusyButton></DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
