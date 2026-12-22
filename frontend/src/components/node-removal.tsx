"use client";

import { useEffect, useState, type MouseEvent } from "react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { AlertTriangle, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { BusyButton } from "@/components/ui/busy-button";

/** How the Windows agent was installed and what deploys it (system inventory `agentInstallation`) */
export interface AgentInstallation {
  method: "msi" | "script" | "unknown";
  productCode?: string | null;
  msiVersion?: string | null;
  deployedBy: { kind: string; name?: string | null; gpo?: string | null; applyOnce?: boolean | null; comesBack?: boolean | null }[];
  evidence?: string[];
  /** How the agent updates itself and how its last MSI upgrade ended */
  selfUpdate?: {
    mode: "msi" | "zip" | "off";
    offReason?: string | null;
    version?: string | null;
    result?: "started" | "succeeded" | "failed" | null;
    at?: string | null;
    message?: string | null;
  } | null;
}

type T = (key: string, vars?: Record<string, string | number>) => string;

/** "MSI 0.9.4" / "Install script" / "Unknown (MSI marker without package)" */
export function installMethodText(t: T, inst: AgentInstallation): string {
  return inst.method === "msi" && inst.msiVersion
    ? t("agentInstallation.msiVersion", { version: inst.msiVersion })
    : t(`agentInstallation.method.${inst.method}`);
}

/** One deployment in words: kind, name, GPO, applied once */
export function deploymentText(t: T, d: AgentInstallation["deployedBy"][number]): string {
  return [
    t(`agentInstallation.kinds.${d.kind}`),
    d.name ? `"${d.name}"` : null,
    d.gpo ? t("agentInstallation.inGpo", { gpo: d.gpo }) : null,
    d.applyOnce ? t("agentInstallation.applyOnce") : null,
  ].filter(Boolean).join(" ");
}

/** Removal fields of GET /api/v1/nodes/{id} (#160). */
export interface NodeRemovalInfo {
  removalState?: "uninstall_pending" | "uninstall_failed" | "uninstalled" | null;
  removalRequestedAt?: string | null;
  removalRequestedBy?: string | null;
  removalDeleteAfter?: boolean;
  uninstalledAt?: string | null;
  canDelete?: boolean;
  forceDeleteAfter?: string | null;
  /** why the agent could not be removed (its uninstall's report, e.g. msiexec's exit code) */
  removalDetail?: string | null;
}

interface Props {
  nodeId: string;
  hostname: string;
  removal: NodeRemovalInfo;
  /** how the agent was installed: shown in the dialog, with a warning for deployments that install it again */
  installation?: AgentInstallation | null;
  onChanged: () => void;
  /** opened from elsewhere (a menu): pass open/onOpenChange, and trigger={false} for no button */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  trigger?: boolean;
}

/** Typing the hostname confirms a destructive action. */
function HostnameConfirm({ hostname, value, onChange }: { hostname: string; value: string; onChange: (v: string) => void }) {
  const { t } = useI18n();
  return (
    <div className="space-y-2">
      <Label htmlFor="confirm-hostname">{t("nodes.removal.confirmHostname", { hostname })}</Label>
      <Input id="confirm-hostname" value={value} autoComplete="off" onChange={(e) => onChange(e.target.value)} placeholder={hostname} />
    </div>
  );
}

/** "Remove node…" button and dialog: uninstall the agent, optionally delete the node afterwards. */
export function RemoveNodeButton({ nodeId, hostname, installation, onChanged, open: openProp, onOpenChange, trigger = true }: Props) {
  const { t } = useI18n();
  const [ownOpen, setOwnOpen] = useState(false);
  const open = openProp ?? ownOpen;
  const setOpen = onOpenChange ?? setOwnOpen;
  const [deleteAfter, setDeleteAfter] = useState(false);
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const router = useRouter();

  const submit = async () => {
    setBusy(true);
    try {
      const res = await apiClient.request(`/nodes/${nodeId}/uninstall`, {
        method: "POST",
        body: JSON.stringify({ deleteAfterUninstall: deleteAfter }),
        headers: { "Content-Type": "application/json" },
      });
      setOpen(false);
      setConfirm("");
      if (!res.ok) {
        // apiClient shows the error; the node may have changed meanwhile (e.g. another
        // admin's request), so show its current state instead of the old one.
        onChanged();
        return;
      }
      if (deleteAfter) {
        // The node page goes away with the node; the list shows the progress.
        toast.success(t("nodes.removal.requested", { hostname }));
        router.push("/nodes");
      } else {
        onChanged();
      }
    } finally {
      setBusy(false);
    }
  };

  const option = (value: boolean, title: string, text: string) => (
    <label className={`flex gap-3 rounded-md border p-3 cursor-pointer ${deleteAfter === value ? "border-red-500 bg-red-500/5" : "border-border"}`}>
      <input type="radio" name="removal-mode" className="mt-1" checked={deleteAfter === value} onChange={() => setDeleteAfter(value)} />
      <span>
        <span className="block font-medium">{title}</span>
        <span className="block text-sm text-muted-foreground">{text}</span>
      </span>
    </label>
  );

  return (
    <>
      {trigger && (
        <Button variant="outline" size="sm" className="border-red-500/60 text-red-500 hover:bg-red-500/10" onClick={() => setOpen(true)}>
          <Trash2 aria-hidden="true" />{t("nodes.removal.button")}
        </Button>
      )}
      <Dialog open={open} onOpenChange={(o) => { setOpen(o); if (!o) setConfirm(""); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("nodes.removal.title", { hostname })}</DialogTitle>
            <DialogDescription>{t("nodes.removal.description")}</DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            {installation && (
              <p className="text-sm" data-testid="removal-installed-by">
                <span className="text-muted-foreground">{t("nodes.removal.installedBy")}</span> {installMethodText(t, installation)}
                {installation.method === "msi" && <span className="text-muted-foreground"> - {t("nodes.removal.msiRemoved")}</span>}
              </p>
            )}
            {installation && installation.deployedBy.some((d) => d.comesBack) && (
              <div className="rounded-md border border-amber-500 bg-amber-500/10 p-3 text-sm" data-testid="removal-reinstall-warning">
                <p className="font-medium text-amber-600 dark:text-amber-400">{t("nodes.removal.reinstallTitle")}</p>
                <ul className="mt-1 list-disc pl-5">
                  {installation.deployedBy.filter((d) => d.comesBack).map((d, i) => <li key={i}>{deploymentText(t, d)}</li>)}
                </ul>
                <p className="mt-1 text-muted-foreground">{t("nodes.removal.reinstallHint")}</p>
              </div>
            )}
            {option(false, t("nodes.removal.uninstallOnly"), t("nodes.removal.uninstallOnlyText"))}
            {option(true, t("nodes.removal.uninstallAndDelete"), t("nodes.removal.uninstallAndDeleteText"))}
            <p className="text-xs text-muted-foreground">{t("nodes.removal.offlineHint")}</p>
            <HostnameConfirm hostname={hostname} value={confirm} onChange={setConfirm} />
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)}>{t("common.cancel")}</Button>
            <BusyButton className="bg-red-600 hover:bg-red-700 text-white" disabled={busy || confirm !== hostname} onAction={submit}>
              {deleteAfter ? t("nodes.removal.uninstallAndDelete") : t("nodes.removal.uninstallOnly")}
            </BusyButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

/** Status of a removal on the node page, with cancel and delete actions. */
export function NodeRemovalBanner({ nodeId, hostname, removal, onChanged }: Props) {
  const { t } = useI18n();
  const router = useRouter();
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const state = removal.removalState;

  // While the agent has not answered, follow the request: refresh the page when
  // the state changes and leave it once the background task deleted the node.
  useEffect(() => {
    if (state !== "uninstall_pending") return;
    const timer = setInterval(async () => {
      const res = await apiClient.richGet<NodeRemovalInfo>(`/nodes/${nodeId}`, { showErrorToast: false });
      if (res.status === 404) {
        clearInterval(timer);
        toast.success(t("nodes.removal.removed", { hostname }));
        router.push("/nodes");
      } else if (res.ok && res.data?.removalState !== state) {
        clearInterval(timer);
        onChanged();
      }
    }, 10000);
    return () => clearInterval(timer);
  }, [state, nodeId, hostname, onChanged, router, t]);

  if (!state) return null;

  const fmt = (iso?: string | null) => (iso ? formatDateTime(iso) : "-");
  const forceAllowed = !!removal.forceDeleteAfter && new Date(removal.forceDeleteAfter) <= new Date();
  const canDeleteNow = removal.canDelete || forceAllowed;

  const cancel = async () => {
    setBusy(true);
    try {
      await apiClient.request(`/nodes/${nodeId}/uninstall`, { method: "DELETE" });
      // Reload on success and on errors (apiClient shows them): a rejected request
      // usually means the state changed, e.g. the agent already picked up the job.
      onChanged();
    } finally {
      setBusy(false);
    }
  };

  const deleteNode = async () => {
    setBusy(true);
    try {
      const res = await apiClient.request(`/nodes/${nodeId}${removal.canDelete ? "" : "?force=true"}`, { method: "DELETE" });
      setDeleteOpen(false);
      if (!res.ok) {
        // apiClient shows the error. The node is not in the state this banner shows
        // (e.g. the agent was reinstalled and reactivated it): reload it.
        onChanged();
        return;
      }
      toast.success(t("nodes.removal.removed", { hostname }));
      router.push("/nodes");
    } finally {
      setBusy(false);
    }
  };

  const message =
    state === "uninstalled"
      ? t("nodes.removal.stateUninstalled", { time: fmt(removal.uninstalledAt) })
      : state === "uninstall_failed"
        ? t("nodes.removal.stateFailed")
        : t(removal.removalDeleteAfter ? "nodes.removal.statePendingDelete" : "nodes.removal.statePending", {
            time: fmt(removal.removalRequestedAt),
            user: removal.removalRequestedBy || "-",
          });

  return (
    <div className={`mb-6 rounded-md border p-4 flex flex-wrap items-start justify-between gap-3 ${state === "uninstalled" ? "border-zinc-500 bg-zinc-500/10" : "border-amber-500 bg-amber-500/10"}`}>
      <div className="flex gap-3 min-w-0">
        <AlertTriangle className={`h-5 w-5 mt-0.5 shrink-0 ${state === "uninstalled" ? "text-muted-foreground" : "text-amber-500"}`} />
        <div className="space-y-1 min-w-0">
          <p className="font-medium">{message}</p>
          {state === "uninstall_failed" && removal.removalDetail && (
            <p className="text-sm" data-testid="removal-failed-detail">{t("nodes.removal.failedDetail", { detail: removal.removalDetail })}</p>
          )}
          {state !== "uninstalled" && removal.forceDeleteAfter && (
            <p className="text-sm text-muted-foreground">
              {forceAllowed ? t("nodes.removal.forceAllowed") : t("nodes.removal.forceFrom", { time: fmt(removal.forceDeleteAfter) })}
            </p>
          )}
        </div>
      </div>
      <div className="flex flex-wrap gap-2">
        {state !== "uninstalled" && (
          <BusyButton variant="outline" disabled={busy} onAction={cancel}>{t("nodes.removal.cancelRequest")}</BusyButton>
        )}
        {canDeleteNow && (
          <Button className="bg-red-600 hover:bg-red-700 text-white" disabled={busy} onClick={() => setDeleteOpen(true)}>
            <Trash2 className="h-4 w-4 mr-1" /> {removal.canDelete ? t("nodes.removal.deleteNode") : t("nodes.removal.deleteAnyway")}
          </Button>
        )}
      </div>
      <Dialog open={deleteOpen} onOpenChange={(o) => { setDeleteOpen(o); if (!o) setConfirm(""); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("nodes.removal.deleteTitle", { hostname })}</DialogTitle>
            <DialogDescription>
              {removal.canDelete ? t("nodes.removal.deleteText") : t("nodes.removal.deleteAnywayText")}
            </DialogDescription>
          </DialogHeader>
          <HostnameConfirm hostname={hostname} value={confirm} onChange={setConfirm} />
          <DialogFooter>
            <Button variant="outline" onClick={() => setDeleteOpen(false)}>{t("common.cancel")}</Button>
            <BusyButton className="bg-red-600 hover:bg-red-700 text-white" disabled={busy || confirm !== hostname} onAction={deleteNode}>
              {t("nodes.removal.deleteNode")}
            </BusyButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

/** Removal badge for the node list, with "Cancel" while the request is open. */
export function NodeRemovalStatus({ nodeId, state, onChanged }: { nodeId: string; state?: NodeRemovalInfo["removalState"]; onChanged: () => void }) {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const [busy, setBusy] = useState(false);
  if (!state) return null;

  const cancel = async (e: MouseEvent) => {
    e.stopPropagation(); // the grid card itself opens the node
    setBusy(true);
    try {
      await apiClient.request(`/nodes/${nodeId}/uninstall`, { method: "DELETE" });
      onChanged(); // also after an error (apiClient shows it): the list shows the current state
    } finally {
      setBusy(false);
    }
  };

  const style =
    state === "uninstalled" ? "bg-zinc-500/20 text-foreground" : state === "uninstall_failed" ? "bg-red-500/20 text-red-400" : "bg-amber-500/20 text-amber-400";
  const label =
    state === "uninstalled" ? "nodes.removal.badgeUninstalled" : state === "uninstall_failed" ? "nodes.removal.badgeFailed" : "nodes.removal.badgePending";

  return (
    <span className="mt-2 flex flex-wrap items-center gap-2">
      <span className={`inline-block rounded px-2 py-0.5 text-xs ${style}`}>{t(label)}</span>
      {state !== "uninstalled" && hasPermission("nodes:delete") && (
        <button type="button" aria-busy={busy || undefined} disabled={busy} onClick={cancel} className="text-xs text-muted-foreground underline hover:text-foreground disabled:opacity-50">
          {t("nodes.removal.cancel")}
        </button>
      )}
    </span>
  );
}
