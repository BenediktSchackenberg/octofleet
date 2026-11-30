"use client";

import { useEffect, useState } from "react";
import { AlertTriangle } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";

/** "New job": a command or a package installation for a node, a group or all nodes. Opened with a node
 *  (?target= from the node page) it starts with that node. A job for all nodes shows a warning with the
 *  number of nodes and is created only after it is confirmed. `onCreated` gets the new job's ID. */

interface Choice { id: string; name: string }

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
  const [nodes, setNodes] = useState<Choice[]>([]);
  const [groups, setGroups] = useState<Choice[]>([]);

  useEffect(() => {
    Promise.all([
      apiClient.get<any>(`/packages`, { showErrorToast: false }).catch(() => null),
      apiClient.get<any>(`/nodes`, { showErrorToast: false }).catch(() => null),
      apiClient.get<any>(`/groups`, { showErrorToast: false }).catch(() => null),
    ]).then(([pkgRes, nodeRes, groupRes]) => {
      setPackages(pkgRes?.packages || (Array.isArray(pkgRes) ? pkgRes : []));
      const list: { id: string; node_id?: string; hostname?: string }[] = nodeRes?.nodes || (Array.isArray(nodeRes) ? nodeRes : []);
      setNodes(list.map((n) => ({ id: n.id, name: n.hostname || n.id })));
      // Opened from a node page (?target=<node ID, UUID or hostname>): that node
      const match = initialNode && list.find((n) =>
        n.id === initialNode || n.node_id === initialNode || n.hostname?.toLowerCase() === initialNode.toLowerCase());
      if (match) { setTargetType("device"); setTargetId(match.id); }
      setGroups(groupRes?.groups || (Array.isArray(groupRes) ? groupRes : []));
    });
  }, [initialNode]);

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

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const version = versions.find((v) => v.id === versionId);
      const commandData: Record<string, unknown> = jobType === "run"
        ? { command: command.split(" "), timeout: 300 }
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
                {t("jobsPage.create.allWarning", { count: nodes.length })}
              </p>
              <label className="mt-2 flex items-center gap-2">
                <input type="checkbox" checked={allConfirmed} onChange={(e) => setAllConfirmed(e.target.checked)} />
                {t("jobsPage.create.allConfirm", { count: nodes.length })}
              </label>
            </div>
          )}
          {targetType === "device" && (
            <div>
              <Label htmlFor="job-device">{t("jobsPage.create.selectDevice")}</Label>
              <select id="job-device" value={targetId} onChange={(e) => setTargetId(e.target.value)} className={field} required>
                <option value="">{t("jobsPage.create.chooseDevice")}</option>
                {nodes.map((n) => (<option key={n.id} value={n.id}>{n.name}</option>))}
              </select>
            </div>
          )}
          {targetType === "group" && (
            <div>
              <Label htmlFor="job-group">{t("jobsPage.create.selectGroup")}</Label>
              <select id="job-group" value={targetId} onChange={(e) => setTargetId(e.target.value)} className={field} required>
                <option value="">{t("jobsPage.create.chooseGroup")}</option>
                {groups.map((g) => (<option key={g.id} value={g.id}>{g.name}</option>))}
              </select>
            </div>
          )}
          {jobType === "run" ? (
            <div>
              <Label htmlFor="job-command">{t("jobsPage.create.command")}</Label>
              <input id="job-command" name="command" type="text" value={command} onChange={(e) => setCommand(e.target.value)}
                placeholder={t("jobsPage.create.commandPlaceholder")} className={`${field} font-mono`} required />
            </div>
          ) : (
            <>
              <div>
                <Label htmlFor="job-package">{t("jobsPage.create.package")}</Label>
                <select id="job-package" value={packageId} onChange={(e) => { setPackageId(e.target.value); setVersionId(""); }} className={field} required>
                  <option value="">{t("jobsPage.create.choosePackage")}</option>
                  {packages.map((p) => (<option key={p.id} value={p.id}>{p.name}</option>))}
                </select>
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
            <Button type="submit" disabled={saving || (targetType === "all" && !allConfirmed)
              || (jobType === "install_package" && (!packageId || !versionId || versions.length === 0))}>
              {saving ? t("jobsPage.create.creating") : t("jobsPage.create.submit")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
