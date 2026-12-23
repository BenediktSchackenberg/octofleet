"use client";
import { useTabParam } from "@/hooks/useTabParam";
import { apiClient } from "@/lib/api-client";

import { Fragment, useState, useEffect } from "react";
import { Eye, HardDrive, Loader2, Play, Plus, RefreshCw, Trash2 } from "lucide-react";
import Link from "next/link";
import { formatDateTime } from "@/lib/format";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { SearchSelect, type SearchOption } from "@/components/search-select";
import { OsIcon } from "@/components/ui/os-icon";
import { BusyButton } from "@/components/ui/busy-button";


// Types
interface ProvisioningTask {
  id: string;
  mac_address: string;
  hostname: string | null;
  platform: string;
  image_name: string | null;
  image_display_name: string | null;
  status: string;
  status_message: string | null;
  progress_percent: number;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

interface ProvisioningImage {
  id: string;
  name: string;
  display_name: string;
  os_type: string | null;
  os_version: string | null;
  edition: string | null;
  architecture: string;
  is_active: boolean;
}

interface ProvisioningTemplate {
  platform: string;
  display_name: string;
  drivers: string[];
  notes: string | null;
  is_active: boolean;
}

// API Functions
async function fetchApi<T>(endpoint: string, options?: RequestInit): Promise<T> {
  const result = await apiClient.request<T>(endpoint, { ...options, showErrorToast: false, headers: { "Content-Type": "application/json", ...options?.headers } });
  const res = result.data;
  if (!res) {
    throw new Error('API request failed');
  }
  return res as T;
}

type T = (key: string, vars?: Record<string, string | number>) => string;
const FIELD = "w-full rounded-md border bg-background px-3 py-2 text-sm";

function Heading({ children }: { children: React.ReactNode }) {
  return <legend className="mb-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">{children}</legend>;
}
const STATUSES = ["pending", "queued", "booting", "installing", "completed", "failed"];
const STATUS_TEXT: Record<string, string> = {
  pending: "text-amber-600 dark:text-amber-500", queued: "text-amber-600 dark:text-amber-500",
  booting: "text-blue-600 dark:text-blue-400", installing: "text-blue-600 dark:text-blue-400",
  completed: "text-green-600 dark:text-green-500", failed: "text-red-600 dark:text-red-500",
};
const isWindows = (osType: string | null) => osType === "windows-server" || osType === "windows";

/** A state as coloured text with the progress while it installs */
function TaskState({ task, t }: { task: ProvisioningTask; t: T }) {
  const label = STATUSES.includes(task.status) ? t(`provisioningPage.status.${task.status}`) : task.status;
  return (
    <span className={`inline-flex items-center gap-1.5 ${STATUS_TEXT[task.status] ?? ""}`}>
      {(task.status === "installing" || task.status === "booting") && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />}
      {label}{task.status === "installing" && <span className="tabular-nums"> {task.progress_percent}%</span>}
    </span>
  );
}

interface PickedNode { id: string; node_id: string; hostname: string | null; os_name: string | null }
interface PickAnswer { nodes: PickedNode[]; total: number; matched: number }

function NewJobDialog({ isOpen, onClose, onCreated, images, templates, t }: {
  isOpen: boolean; onClose: () => void; onCreated: () => void; images: ProvisioningImage[]; templates: ProvisioningTemplate[]; t: T;
}) {
  const p = (key: string, vars?: Record<string, string | number>) => t(`provisioningPage.new.${key}`, vars);
  const [hostname, setHostname] = useState("");
  const [mac, setMac] = useState("");
  const [selectedImage, setSelectedImage] = useState<string>("");
  const [selectedPlatform, setSelectedPlatform] = useState<string>("");
  const [networkMode, setNetworkMode] = useState<"dhcp" | "static">("dhcp");
  const [staticIp, setStaticIp] = useState("");
  const [gateway, setGateway] = useState("");
  const [domainJoin, setDomainJoin] = useState(false);
  const [domainName, setDomainName] = useState("");
  const [installAgent, setInstallAgent] = useState(true);
  const [enableRdp, setEnableRdp] = useState(true);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<"manual" | "vm">("manual");
  const [hypervisorNode, setHypervisorNode] = useState<string>("");
  const [cpuCount, setCpuCount] = useState(4);
  const [memoryGb, setMemoryGb] = useState(8);
  const [diskSizeGb, setDiskSizeGb] = useState(100);
  const [vswitch, setVswitch] = useState("Default Switch");
  // the hypervisor is found with the server's node search, 20 at a time (it loaded every node)
  const [hits, setHits] = useState<{ options: SearchOption[]; more: number }>({ options: [], more: 0 });
  const search = (q: string) => {
    apiClient.get<PickAnswer>(`/nodes/pick?limit=20&q=${encodeURIComponent(q.trim())}`, { showErrorToast: false })
      .then((res) => res && setHits({ options: res.nodes.map((n) => ({ id: n.node_id, label: n.hostname || n.node_id, hint: n.os_name ?? undefined })), more: Math.max(0, res.matched - res.nodes.length) }))
      .catch(() => undefined);
  };
  useEffect(() => { if (isOpen && mode === "vm") search(""); }, [isOpen, mode]);

  const isValidMac = (value: string) => /^([0-9A-F]{2}:){5}[0-9A-F]{2}$/.test(value.toUpperCase().replace(/-/g, ":"));

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (mode === "manual" && !isValidMac(mac)) { setError(p("invalidMac")); return; }
    if (mode === "vm" && !hypervisorNode) { setError(p("needHypervisor")); return; }
    if (mode === "vm" && !hostname) { setError(p("needHostname")); return; }
    if (!selectedPlatform) { setError(p("needPlatform")); return; }
    if (!selectedImage) { setError(p("needImage")); return; }
    setIsSubmitting(true);
    const res = mode === "manual"
      ? await apiClient.richPost("/provisioning/tasks", {
          mac_address: mac.toUpperCase().replace(/-/g, ":"), hostname: hostname || null, platform: selectedPlatform, image_name: selectedImage,
          use_dhcp: networkMode === "dhcp", static_ip: networkMode === "static" ? staticIp : null,
          domain_name: domainJoin ? domainName : null, install_octofleet_agent: installAgent, enable_rdp: enableRdp,
        }, { showErrorToast: false })
      : await apiClient.richPost("/provisioning/vm/create", {
          hostname, hypervisor_node_id: hypervisorNode, cpu: cpuCount, memory_gb: memoryGb, generation: 2,
          disks: [{ size_gb: diskSizeGb, purpose: "os", type: "dynamic" }], network: { vswitch, vlan: null },
          image_name: selectedImage, use_dhcp: networkMode === "dhcp",
          static_ip: networkMode === "static" ? staticIp : null, gateway: networkMode === "static" ? gateway : null,
          domain_name: domainJoin ? domainName : null, install_agent: installAgent,
        }, { showErrorToast: false });
    setIsSubmitting(false);
    if (!res.ok) { setError(res.error || p("createError")); return; }
    setHostname(""); setMac(""); setSelectedImage(""); setSelectedPlatform(""); setHypervisorNode("");
    onCreated();
    onClose();
  };

  return (
    <Dialog open={isOpen} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader><DialogTitle>{p("title")}</DialogTitle></DialogHeader>
        <form onSubmit={handleSubmit} className="space-y-6 text-sm">
          <fieldset>
            <Heading>{p("mode")}</Heading>
            <div className="space-y-1">
              {(["manual", "vm"] as const).map((m) => (
                <label key={m} className="flex items-start gap-2">
                  <input type="radio" name="mode" className="mt-1" checked={mode === m} onChange={() => setMode(m)} />
                  <span><span className="font-medium">{p(`modes.${m}`)}</span> <span className="text-muted-foreground">{p(`modes.${m}Hint`)}</span></span>
                </label>
              ))}
            </div>
          </fieldset>

          <fieldset className="grid gap-3 sm:grid-cols-2">
            <Heading>{p("identity")}</Heading>
            <label className="grid gap-1">{mode === "vm" ? p("hostnameRequired") : p("hostname")}
              <input value={hostname} onChange={(e) => setHostname(e.target.value)} placeholder="WEB-SERVER-01" className={FIELD} /></label>{/* i18n-ignore */}
            {mode === "manual" ? (
              <label className="grid gap-1">{p("mac")}
                <input value={mac} onChange={(e) => setMac(e.target.value)} placeholder="00:15:5D:00:23:03" className={`${FIELD} font-mono`} /></label>
            ) : (
              <div className="grid gap-1">
                <SearchSelect options={hits.options} value={hypervisorNode || null} onChange={(id) => setHypervisorNode(id ?? "")}
                  onQuery={search} more={hits.more} label={p("hypervisor")} placeholder={p("chooseHypervisor")} />
              </div>
            )}
            {mode === "vm" && (
              <div className="grid grid-cols-2 gap-3 sm:col-span-2 sm:grid-cols-4">
                <label className="grid gap-1">{p("cpus")}<input type="number" min={1} max={32} value={cpuCount} onChange={(e) => setCpuCount(parseInt(e.target.value) || 4)} className={FIELD} /></label>
                <label className="grid gap-1">{p("memory")}<input type="number" min={1} max={256} value={memoryGb} onChange={(e) => setMemoryGb(parseInt(e.target.value) || 8)} className={FIELD} /></label>
                <label className="grid gap-1">{p("disk")}<input type="number" min={20} max={2000} value={diskSizeGb} onChange={(e) => setDiskSizeGb(parseInt(e.target.value) || 100)} className={FIELD} /></label>
                <label className="grid gap-1">{p("vswitch")}<input value={vswitch} onChange={(e) => setVswitch(e.target.value)} className={FIELD} /></label>
              </div>
            )}
          </fieldset>

          <fieldset className="grid gap-3 sm:grid-cols-2">
            <Heading>{p("system")}</Heading>
            <label className="grid gap-1">{p("platform")}
              <select value={selectedPlatform} onChange={(e) => setSelectedPlatform(e.target.value)} className={FIELD}>
                <option value="">{p("choose")}</option>
                {templates.map((tmpl) => <option key={tmpl.platform} value={tmpl.platform}>{tmpl.display_name}</option>)}
              </select></label>
            <label className="grid gap-1">{p("image")}
              <select value={selectedImage} onChange={(e) => setSelectedImage(e.target.value)} className={FIELD}>
                <option value="">{p("choose")}</option>
                {images.map((img) => <option key={img.name} value={img.name}>{img.display_name} ({img.architecture}{img.edition ? `, ${img.edition}` : ""})</option>)}
              </select></label>
          </fieldset>

          {(
            <>
              <fieldset className="space-y-2">
                <Heading>{p("network")}</Heading>
                <div className="flex gap-4">
                  <label className="flex items-center gap-2"><input type="radio" name="network" checked={networkMode === "dhcp"} onChange={() => setNetworkMode("dhcp")} />DHCP</label>{/* i18n-ignore */}
                  <label className="flex items-center gap-2"><input type="radio" name="network" checked={networkMode === "static"} onChange={() => setNetworkMode("static")} />{p("staticIp")}</label>
                </div>
                {networkMode === "static" && (
                  <div className="grid gap-3 sm:grid-cols-2">
                    <label className="grid gap-1">{p("ipAddress")}<input value={staticIp} onChange={(e) => setStaticIp(e.target.value)} placeholder="10.20.0.100" className={`${FIELD} font-mono`} /></label>
                    {mode === "vm" && <label className="grid gap-1">{p("gateway")}<input value={gateway} onChange={(e) => setGateway(e.target.value)} placeholder="10.20.0.1" className={`${FIELD} font-mono`} /></label>}
                  </div>
                )}
              </fieldset>
              <fieldset className="space-y-2">
                <Heading>{p("options")}</Heading>
                <label className="flex items-center gap-2"><input type="checkbox" checked={domainJoin} onChange={(e) => setDomainJoin(e.target.checked)} />{p("joinDomain")}</label>
                {domainJoin && <input value={domainName} onChange={(e) => setDomainName(e.target.value)} placeholder="corp.example" aria-label={p("domain")} className={FIELD} />}{/* i18n-ignore: example domain */}
                <label className="flex items-center gap-2"><input type="checkbox" checked={installAgent} onChange={(e) => setInstallAgent(e.target.checked)} />{p("installAgent")}</label>
                {mode === "manual" && <label className="flex items-center gap-2"><input type="checkbox" checked={enableRdp} onChange={(e) => setEnableRdp(e.target.checked)} />{p("enableRdp")}</label>}
              </fieldset>
            </>
          )}

          {error && <p role="alert" className="text-red-500">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={isSubmitting}>{t("common.cancel")}</Button>
            <Button type="submit" disabled={isSubmitting}>{isSubmitting ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Play aria-hidden="true" />}{p("create")}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export default function ProvisioningPage() {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const { hasPermission } = useAuth();
  const canRevealBootUrl = hasPermission("nodes:write"); // also creates jobs (POST /provisioning/tasks)
  const [showNewJob, setShowNewJob] = useState(false);
  const [activeTab, setActiveTab] = useTabParam<"queue" | "templates" | "images">("queue", ["queue", "templates", "images"]);
  const [tasks, setTasks] = useState<ProvisioningTask[]>([]);
  const [images, setImages] = useState<ProvisioningImage[]>([]);
  const [templates, setTemplates] = useState<ProvisioningTemplate[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [bootstrap, setBootstrap] = useState<{ taskId: string; bootUrl: string } | null>(null);

  const loadData = async () => {
    setIsLoading(true);
    try {
      const [tasksData, imagesData, templatesData] = await Promise.all([
        fetchApi<ProvisioningTask[]>("/provisioning/tasks"),
        fetchApi<ProvisioningImage[]>("/provisioning/images"),
        fetchApi<ProvisioningTemplate[]>("/provisioning/templates"),
      ]);
      setTasks(tasksData);
      setImages(imagesData);
      setTemplates(templatesData);
      setBootstrap(current => current && tasksData.some(task => task.id === current.taskId && task.status !== "completed" && task.status !== "failed") ? current : null);
      setError(null);
    } catch {
      setError(t("provisioningPage.loadError"));
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    const initial = setTimeout(loadData, 0);
    const interval = setInterval(loadData, 10000);
    return () => { clearTimeout(initial); clearInterval(interval); };
  }, []);

  const handleDeleteTask = async (task: ProvisioningTask) => {
    if (!(await confirm({ title: t("provisioningPage.confirmDelete", { name: task.hostname || task.mac_address }),
      confirmLabel: t("common.delete"), tone: "danger", testId: "provisioning-task-delete-confirm" }))) return;
    // the path was /api/v1 twice (the client adds it), so deleting always failed
    const res = await apiClient.request(`/provisioning/tasks/${task.id}`, { method: "DELETE", showErrorToast: false });
    if (!res.ok) setError(res.error || t("provisioningPage.deleteError"));
    else setBootstrap(current => current?.taskId === task.id ? null : current);
    loadData();
  };

  const handleShowBootstrap = async (taskId: string) => {
    if (bootstrap?.taskId === taskId) {
      setBootstrap(null);
      return;
    }
    try {
      const data = await fetchApi<{ boot_url: string }>(`/provisioning/tasks/${taskId}/bootstrap`);
      setBootstrap({ taskId, bootUrl: data.boot_url });
    } catch (err) {
      setError(err instanceof Error ? err.message : t("provisioningSecurity.bootUrlError"));
    }
  };

  const first = isLoading && tasks.length === 0 && images.length === 0;

  return (
    <div className="p-6 space-y-8">
      {dialog}
      <PageHeader
        title={t("provisioningPage.title")}
        description={t("provisioningPage.description")}
        actions={<>
          <BusyButton size="sm" variant="outline" onAction={loadData}><RefreshCw className={isLoading ? "animate-spin" : ""} aria-hidden="true" />{t("common.refresh")}</BusyButton>
          <Button size="sm" variant="outline" asChild><Link href="/provisioning/admin"><HardDrive aria-hidden="true" />{t("provisioningPage.manage")}</Link></Button>
          {canRevealBootUrl && <Button size="sm" variant="outline" onClick={() => setShowNewJob(true)}><Plus aria-hidden="true" />{t("provisioningPage.newJob")}</Button>}
        </>}
      />

      {error && (
        <p role="alert" className="flex items-center gap-2 text-sm text-red-500">
          {error}<button type="button" className="underline" onClick={loadData}>{t("provisioningPage.retry")}</button>
        </p>
      )}

      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList variant="line">
          <TabsTrigger value="queue">{t("provisioningPage.tabs.queue")} <span className="text-muted-foreground">{tasks.length}</span></TabsTrigger>
          <TabsTrigger value="templates">{t("provisioningPage.tabs.templates")} <span className="text-muted-foreground">{templates.length}</span></TabsTrigger>
          <TabsTrigger value="images">{t("provisioningPage.tabs.images")} <span className="text-muted-foreground">{images.length}</span></TabsTrigger>
        </TabsList>
      </Tabs>

      {first ? (
        <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
      ) : activeTab === "queue" ? (
        tasks.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("provisioningPage.noTasks")}</p>
        ) : (
          <Table>
            <TableHeader><TableRow>
              <TableHead>{t("provisioningPage.col.machine")}</TableHead><TableHead>{t("provisioningPage.col.mac")}</TableHead>
              <TableHead>{t("provisioningPage.col.image")}</TableHead><TableHead>{t("provisioningPage.col.platform")}</TableHead>
              <TableHead>{t("provisioningPage.col.state")}</TableHead><TableHead>{t("provisioningPage.col.message")}</TableHead>
              <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {tasks.map((task) => (
                <Fragment key={task.id}>
                <TableRow className="align-top">
                  <TableCell className="font-medium">{task.hostname || "-"}</TableCell>
                  <TableCell className="font-mono">{task.mac_address}</TableCell>
                  <TableCell>{task.image_display_name || task.image_name || "-"}</TableCell>
                  <TableCell>{task.platform}</TableCell>
                  <TableCell><TaskState task={task} t={t} /></TableCell>
                  <TableCell className="whitespace-normal text-muted-foreground">{task.status_message || t("provisioningPage.created", { time: formatDateTime(task.created_at) })}</TableCell>
                  <TableCell className="text-right whitespace-nowrap">
                    {canRevealBootUrl && task.status !== "completed" && task.status !== "failed" && (
                      <Button size="sm" variant="ghost" onClick={() => handleShowBootstrap(task.id)} title={t("provisioningSecurity.showBootUrl")}
                        aria-label={t("provisioningSecurity.showBootUrlFor", { name: task.hostname || task.mac_address })}
                        aria-expanded={bootstrap?.taskId === task.id}><Eye aria-hidden="true" /></Button>
                    )}
                    <Button size="sm" variant="ghost" className="text-red-600 dark:text-red-500" onClick={() => handleDeleteTask(task)}
                      aria-label={t("provisioningPage.deleteNamed", { name: task.hostname || task.mac_address })}><Trash2 aria-hidden="true" /></Button>
                  </TableCell>
                </TableRow>
                {bootstrap?.taskId === task.id && (
                  <TableRow>
                    <TableCell colSpan={7} className="whitespace-normal text-sm">
                      <p className="text-amber-600 dark:text-amber-500">{t("provisioningSecurity.bootUrlWarning")}</p>
                      <code className="mt-1 block break-all select-all font-mono text-xs">{bootstrap.bootUrl}</code>
                    </TableCell>
                  </TableRow>
                )}
                </Fragment>
              ))}
            </TableBody>
          </Table>
        )
      ) : activeTab === "templates" ? (
        templates.length === 0 ? <p className="text-sm text-muted-foreground">{t("provisioningPage.noTemplates")}</p> : (
          <Table>
            <TableHeader><TableRow>
              <TableHead>{t("provisioningPage.col.template")}</TableHead><TableHead>{t("provisioningPage.col.platform")}</TableHead>
              <TableHead className="text-right">{t("provisioningPage.col.drivers")}</TableHead><TableHead>{t("provisioningPage.col.state")}</TableHead>
              <TableHead>{t("provisioningPage.col.notes")}</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {templates.map((tmpl) => (
                <TableRow key={tmpl.platform}>
                  <TableCell className="font-medium">{tmpl.display_name}</TableCell>
                  <TableCell className="font-mono">{tmpl.platform}</TableCell>
                  <TableCell className="text-right tabular-nums">{tmpl.drivers.length}</TableCell>
                  <TableCell>{tmpl.is_active ? <span className="text-green-600 dark:text-green-500">{t("provisioningPage.active")}</span> : <span className="text-muted-foreground">{t("provisioningPage.inactive")}</span>}</TableCell>
                  <TableCell className="whitespace-normal text-muted-foreground">{tmpl.notes || ""}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )
      ) : (
        images.length === 0 ? <p className="text-sm text-muted-foreground">{t("provisioningPage.noImages")}</p> : (
          <Table>
            <TableHeader><TableRow>
              <TableHead>{t("provisioningPage.col.image")}</TableHead><TableHead>{t("provisioningPage.col.osType")}</TableHead>
              <TableHead>{t("provisioningPage.col.version")}</TableHead><TableHead>{t("provisioningPage.col.arch")}</TableHead>
              <TableHead>{t("provisioningPage.col.state")}</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {images.map((img) => (
                <TableRow key={img.id}>
                  <TableCell>
                    <span className="inline-flex items-center gap-2"><OsIcon os={isWindows(img.os_type) ? "windows" : "linux"} />
                      <span><span className="font-medium">{img.display_name}</span> <span className="font-mono text-xs text-muted-foreground">{img.name}</span></span></span>
                  </TableCell>
                  <TableCell>{img.os_type}</TableCell>
                  <TableCell>{img.os_version}</TableCell>
                  <TableCell>{img.architecture}</TableCell>
                  <TableCell>{img.is_active ? <span className="text-green-600 dark:text-green-500">{t("provisioningPage.active")}</span> : <span className="text-muted-foreground">{t("provisioningPage.inactive")}</span>}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )
      )}

      <NewJobDialog isOpen={showNewJob} onClose={() => setShowNewJob(false)} onCreated={loadData} images={images} templates={templates} t={t} />
    </div>
  );
}
