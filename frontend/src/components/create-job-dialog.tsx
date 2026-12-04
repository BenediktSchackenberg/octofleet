"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { SearchSelect, groupOptions, type SearchOption } from "@/components/search-select";

/** "New job": a command or a package installation for a node, a group or all nodes. Opened with a node
 *  (?target= from the node page) it starts with that node. A job for all nodes shows a warning with the
 *  number of nodes and is created only after it is confirmed. `onCreated` gets the new job's ID. */

interface Choice { id: string; name: string }
interface PickedNode { id: string; node_id: string; hostname: string | null; os_name: string | null }
interface PickAnswer { nodes: PickedNode[]; total: number; matched: number }

type GroupRow = { id: string; name: string; parent_id: string | null; color?: string | null; member_count?: number };
type PackageRow = Choice & { displayName?: string };
// both lists came as an array or wrapped, depending on the server version
type PackageAnswer = { packages?: PackageRow[] } | PackageRow[];
type GroupAnswer = { groups?: GroupRow[] } | GroupRow[];

const nodeOption = (n: PickedNode): SearchOption => ({ id: n.id, label: n.hostname || n.node_id, hint: n.os_name ?? undefined });
// a node is chosen by search: the server answers 20 matches at a time, never the whole fleet
const PICK_LIMIT = 20;
const PICK_PAUSE_MS = 250;

const field = "mt-1 h-9 w-full rounded-md border border-input bg-background px-3 text-sm";

export function CreateJobDialog({ onClose, onCreated, initialNode }: {
  onClose: () => void; onCreated: (jobId: string) => void; initialNode?: string;
}) {
  const { t } = useI18n();
  const [name, setName] = useState("");
  const [jobType, setJobType] = useState<"run" | "install_package">("run");
  // A single node by default: "all nodes" is a deliberate choice, confirmed below
  const [targetType, setTargetType] = useState("device");
  const [allConfirmed, setAllConfirmed] = useState(false);
  const [targetId, setTargetId] = useState("");
  const [command, setCommand] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [packages, setPackages] = useState<(Choice & { displayName?: string })[]>([]);
  const [packageId, setPackageId] = useState("");
  // the versions with the package they belong to: another package shows "loading" until its own arrive
  const [loaded, setLoaded] = useState<{ packageId: string; versions: { id: string; version: string }[] } | null>(null);
  const [versionId, setVersionId] = useState("");
  // nodes: the matches of the current search, the chosen one (kept when the search changes), all nodes' count
  const [nodeHits, setNodeHits] = useState<{ options: SearchOption[]; more: number }>({ options: [], more: 0 });
  const [chosenNode, setChosenNode] = useState<SearchOption | null>(null);
  const [nodeTotal, setNodeTotal] = useState<number | null>(null);
  const [groups, setGroups] = useState<GroupRow[]>([]);
  const searchSeq = useRef(0);
  const searchTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const searchNodes = useCallback((query: string) => {
    if (searchTimer.current) clearTimeout(searchTimer.current);
    const seq = ++searchSeq.current;
    setNodeHits({ options: [], more: 0 });
    searchTimer.current = setTimeout(() => {
      apiClient.get<PickAnswer>(`/nodes/pick?limit=${PICK_LIMIT}&q=${encodeURIComponent(query.trim())}`, { showErrorToast: false })
        .then((res) => {
          if (seq !== searchSeq.current || !res) return;
          setNodeHits({ options: res.nodes.map(nodeOption), more: Math.max(0, res.matched - res.nodes.length) });
          setNodeTotal(res.total);
        })
        .catch(() => undefined);
    }, query ? PICK_PAUSE_MS : 0);
  }, []);
  useEffect(() => () => { searchSeq.current++; if (searchTimer.current) clearTimeout(searchTimer.current); }, []);

  useEffect(() => {
    let active = true;
    const initialSeq = searchSeq.current;
    Promise.all([
      apiClient.get<PackageAnswer>(`/packages`, { showErrorToast: false }).catch(() => null),
      apiClient.get<GroupAnswer>(`/groups`, { showErrorToast: false }).catch(() => null),
      // the first nodes and the count; opened from a node page (?target=<UUID, node ID or hostname>): that node
      apiClient.get<PickAnswer>(initialNode ? `/nodes/pick?id=${encodeURIComponent(initialNode)}` : `/nodes/pick?limit=${PICK_LIMIT}`,
        { showErrorToast: false }).catch(() => null),
    ]).then(([pkgRes, groupRes, pickRes]) => {
      if (!active) return;
      setPackages(Array.isArray(pkgRes) ? pkgRes : pkgRes?.packages ?? []);
      setGroups(Array.isArray(groupRes) ? groupRes : groupRes?.groups ?? []);
      if (pickRes) {
        setNodeTotal(pickRes.total);
        if (initialNode && pickRes.nodes[0]) {
          const option = nodeOption(pickRes.nodes[0]);
          setChosenNode(option); setTargetType("device"); setTargetId(option.id);
        } else if (searchSeq.current === initialSeq) {
          setNodeHits({ options: pickRes.nodes.map(nodeOption), more: Math.max(0, pickRes.matched - pickRes.nodes.length) });
        }
      }
    });
    return () => { active = false; };
  }, [initialNode]);
  const nodeOptions = chosenNode && !nodeHits.options.some((o) => o.id === chosenNode.id)
    ? [chosenNode, ...nodeHits.options] : nodeHits.options;
  const allCount = nodeTotal ?? 0;

  useEffect(() => {
    if (!packageId) return;
    let active = true;
    apiClient.get<{ versions: { id: string; version: string }[] }>(`/packages/${packageId}`, { showErrorToast: false })
      .then((data) => { if (active) setLoaded({ packageId, versions: data?.versions ?? [] }); })
      .catch(() => { if (active) setLoaded({ packageId, versions: [] }); });
    return () => { active = false; };
  }, [packageId]);
  const versions = loaded?.packageId === packageId ? loaded.versions : [];
  const loadingVersions = !!packageId && loaded?.packageId !== packageId;

  const selectedPackage = packages.find((p) => p.id === packageId);
  // the pickers are not form fields: what is still to choose keeps the button disabled
  const missing = ((targetType === "device" || targetType === "group") && !targetId)
    || (jobType === "install_package" && (!packageId || !versionId));

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const version = versions.find((v) => v.id === versionId);
      const commandData: Record<string, unknown> = jobType === "run"
        // one command line, as typed: the agents run a string in a shell (Windows: PowerShell, Linux: bash -c).
        // Split at spaces it became an argument list, and the Windows agent started its first word as a program.
        ? { command, timeout: 300 }
        : { packageId, versionId, packageName: selectedPackage?.displayName || selectedPackage?.name, version: version?.version };
      const body: Record<string, unknown> = {
        name: name || (jobType === "install_package"
          ? t("jobsPage.create.defaultInstallName", { package: selectedPackage?.name || "?", time: formatDateTime(new Date()) })
          : t("jobsPage.create.defaultName", { time: formatDateTime(new Date()) })),
        targetType,
        commandType: jobType,
        commandData,
      };
      // The target the backend reads: targetId (node or group UUID)
      if ((targetType === "device" || targetType === "group") && targetId) body.targetId = targetId;
      const res = await apiClient.post<{ id?: string }>(`/jobs`, body, { showErrorToast: false });
      if (res?.id) { onClose(); onCreated(String(res.id)); } else setError(t("jobsPage.create.failed"));
    } catch {
      setError(t("jobsPage.create.failed"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{t("jobsPage.create.title")}</DialogTitle>
          <DialogDescription>{t("jobsPage.create.hint")}</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div>
            <Label htmlFor="job-type">{t("jobsPage.create.jobType")}</Label>
            <select id="job-type" value={jobType} onChange={(e) => setJobType(e.target.value as "run" | "install_package")} className={field}>
              <option value="run">{t("jobsPage.create.typeRun")}</option>
              <option value="install_package">{t("jobsPage.create.typeInstall")}</option>
            </select>
          </div>
          <div>
            <Label htmlFor="job-name">{t("jobsPage.create.name")}</Label>
            <input id="job-name" name="name" type="text" value={name} onChange={(e) => setName(e.target.value)} className={field}
              placeholder={jobType === "install_package" ? t("jobsPage.create.namePlaceholderInstall") : t("jobsPage.create.namePlaceholderRun")} />
          </div>
          <div>
            <Label htmlFor="job-target">{t("jobsPage.create.target")}</Label>
            <select id="job-target" value={targetType} onChange={(e) => { setTargetType(e.target.value); setTargetId(""); setAllConfirmed(false); }} className={field}>
              <option value="device">{t("jobsPage.create.targetDevice")}</option>
              <option value="group">{t("jobsPage.create.targetGroup")}</option>
              <option value="all">{t("jobsPage.create.targetAll")}</option>
            </select>
          </div>
          {targetType === "all" && (
            <div role="alert" className="rounded-md border border-amber-500/50 bg-amber-500/10 p-3 text-sm">
              <p className="flex items-start gap-2 text-amber-500">
                <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                {t("jobsPage.create.allWarning", { count: allCount })}
              </p>
              <label className="mt-2 flex items-center gap-2">
                <input type="checkbox" checked={allConfirmed} onChange={(e) => setAllConfirmed(e.target.checked)} />
                {t("jobsPage.create.allConfirm", { count: allCount })}
              </label>
            </div>
          )}
          {targetType === "device" && (
            <div>
              <Label>{t("jobsPage.create.selectDevice")}</Label>
              <div className="mt-1" data-testid="job-device">
                <SearchSelect options={nodeOptions} value={targetId || null} label={t("jobsPage.create.selectDevice")}
                  placeholder={t("jobsPage.create.searchDevice")} onQuery={searchNodes} more={nodeHits.more}
                  onChange={(id) => { setTargetId(id ?? ""); setChosenNode(id ? nodeOptions.find((o) => o.id === id) ?? null : null); if (!id) searchNodes(""); }} />
              </div>
            </div>
          )}
          {targetType === "group" && (
            <div>
              <Label>{t("jobsPage.create.selectGroup")}</Label>
              <div className="mt-1" data-testid="job-group">
                <SearchSelect options={groupOptions(groups)} value={targetId || null} label={t("jobsPage.create.selectGroup")}
                  placeholder={t("jobsPage.create.searchGroup")} onChange={(id) => setTargetId(id ?? "")} />
              </div>
            </div>
          )}
          {jobType === "run" ? (
            <div>
              <Label htmlFor="job-command">{t("jobsPage.create.command")}</Label>
              <input id="job-command" name="command" type="text" value={command} onChange={(e) => setCommand(e.target.value)}
                placeholder={t("jobsPage.create.commandPlaceholder")} className={`${field} font-mono`} required
                aria-describedby="job-command-help" />
              <p id="job-command-help" className="mt-1 text-xs text-muted-foreground">{t("jobsPage.create.commandHelp")}</p>
            </div>
          ) : (
            <>
              <div>
                <Label>{t("jobsPage.create.package")}</Label>
                <div className="mt-1" data-testid="job-package">
                  <SearchSelect options={packages.map((p) => ({ id: p.id, label: p.displayName || p.name, hint: p.displayName && p.displayName !== p.name ? p.name : undefined }))}
                    value={packageId || null} label={t("jobsPage.create.package")} placeholder={t("jobsPage.create.searchPackage")}
                    onChange={(id) => { setPackageId(id ?? ""); setVersionId(""); }} />
                </div>
              </div>
              {packageId && (
                <div>
                  <Label htmlFor="job-version">{t("jobsPage.create.version")}</Label>
                  {loadingVersions ? (
                    <p className="mt-1 text-sm text-muted-foreground">{t("jobsPage.create.loadingVersions")}</p>
                  ) : versions.length > 0 ? (
                    <select id="job-version" value={versionId} onChange={(e) => setVersionId(e.target.value)} className={field} required>
                      <option value="">{t("jobsPage.create.chooseVersion")}</option>
                      {versions.map((v) => (<option key={v.id} value={v.id}>{v.version}</option>))}
                    </select>
                  ) : (
                    <p className="mt-1 text-sm text-amber-500">{t("jobsPage.create.noVersions")}</p>
                  )}
                </div>
              )}
            </>
          )}
          {error && <p className="text-sm text-red-500">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>{t("common.cancel")}</Button>
            <Button type="submit" disabled={saving || missing || (targetType === "all" && !allConfirmed)
              || (jobType === "install_package" && (!packageId || !versionId || versions.length === 0))}>
              {saving ? t("jobsPage.create.creating") : t("jobsPage.create.submit")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
