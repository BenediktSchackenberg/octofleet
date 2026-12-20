"use client";
import { apiClient } from "@/lib/api-client";

import { useState, useEffect, useMemo, useRef, useCallback } from "react";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Loader2 } from "lucide-react";
import { SearchSelect, groupOptions, type SearchOption } from "@/components/search-select";
import { useI18n } from "@/lib/i18n-context";



interface PackageVersion {
  id: string;
  package_name: string;
  display_name: string;
  version: string;
}

interface Group {
  id: string;
  name: string;
  parent_id: string | null;
  color?: string | null;
}

interface PickedNode { id: string; node_id: string; hostname: string | null; os_name: string | null }
interface PickAnswer { nodes: PickedNode[]; total: number; matched: number }

const nodeOption = (n: PickedNode): SearchOption => ({ id: n.id, label: n.hostname || n.node_id, hint: n.os_name ?? undefined });
// a node is chosen by search: the server answers 20 matches at a time (/nodes/pick), never the whole fleet
const PICK_LIMIT = 20;
const PICK_PAUSE_MS = 250;

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated: () => void;
}

export function CreateDeploymentDialog({ open, onOpenChange, onCreated }: Props) {
  const { t } = useI18n();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [packageVersionId, setPackageVersionId] = useState("");
  const [targetType, setTargetType] = useState<"all" | "group" | "node">("all");
  const [targetId, setTargetId] = useState("");
  const [mode, setMode] = useState<"required" | "available" | "uninstall">("required");
  const [scheduledStart, setScheduledStart] = useState("");
  const [scheduledEnd, setScheduledEnd] = useState("");
  const [maintenanceWindowOnly, setMaintenanceWindowOnly] = useState(false);
  const [rolloutStrategy, setRolloutStrategy] = useState<"immediate" | "staged" | "canary" | "percentage">("immediate");
  const [rolloutConfig, setRolloutConfig] = useState<Record<string, any>>({});
  const [loading, setLoading] = useState(false);
  const [packageVersions, setPackageVersions] = useState<PackageVersion[]>([]);
  const [groups, setGroups] = useState<Group[] | null>(null); // null while they load
  const groupChoices = useMemo(() => groupOptions(groups ?? []), [groups]);
  // nodes: the matches of the current search and the chosen one (kept when the search changes)
  const [nodeHits, setNodeHits] = useState<{ options: SearchOption[]; more: number } | null>(null); // null while they load
  const [chosenNode, setChosenNode] = useState<SearchOption | null>(null);
  const searchSeq = useRef(0);
  const searchTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const searchNodes = useCallback((query: string) => {
    if (searchTimer.current) clearTimeout(searchTimer.current);
    const seq = ++searchSeq.current;
    setNodeHits(null);
    searchTimer.current = setTimeout(() => {
      apiClient.get<PickAnswer>(`/nodes/pick?limit=${PICK_LIMIT}&q=${encodeURIComponent(query.trim())}`, { showErrorToast: false })
        .then((res) => {
          if (seq !== searchSeq.current) return;
          setNodeHits(res ? { options: res.nodes.map(nodeOption), more: Math.max(0, res.matched - res.nodes.length) } : { options: [], more: 0 });
        })
        .catch(() => { if (seq === searchSeq.current) setNodeHits({ options: [], more: 0 }); });
    }, query ? PICK_PAUSE_MS : 0);
  }, []);
  useEffect(() => () => { searchSeq.current++; if (searchTimer.current) clearTimeout(searchTimer.current); }, []);
  const nodeOptions = chosenNode && !(nodeHits?.options ?? []).some((o) => o.id === chosenNode.id)
    ? [chosenNode, ...(nodeHits?.options ?? [])] : nodeHits?.options ?? [];

  useEffect(() => {
    if (!open) return;
    let active = true;
    const initialSeq = searchSeq.current;
    Promise.all([
      apiClient.get<PackageVersion[]>(`/package-versions`, { showErrorToast: false }),
      apiClient.get<{ groups: Group[] }>(`/groups`, { showErrorToast: false }),
      // the first nodes by name - not /nodes, which sends the whole fleet with its summaries
      apiClient.get<PickAnswer>(`/nodes/pick?limit=${PICK_LIMIT}`, { showErrorToast: false }).catch(() => null),
    ]).then(([pvRes, groupRes, pickRes]) => {
      if (!active) return;
      if (pvRes) setPackageVersions(pvRes);
      setGroups(groupRes?.groups || []);
      // a search typed meanwhile wins
      if (searchSeq.current === initialSeq) {
        setNodeHits(pickRes ? { options: pickRes.nodes.map(nodeOption), more: Math.max(0, pickRes.matched - pickRes.nodes.length) } : { options: [], more: 0 });
      }
    });
    return () => { active = false; };
  }, [open]);


  async function handleSubmit() {
    if (!name || !packageVersionId) return;
    if (targetType !== "all" && !targetId) return;

    setLoading(true);
    try {
      const data = await apiClient.post<{ id: string }>(`/deployments`, {
          name,
          description: description || null,
          packageVersionId,
          targetType,
          targetId: targetType === "all" ? null : targetId,
          mode,
          scheduledStart: scheduledStart || null,
          scheduledEnd: scheduledEnd || null,
          maintenanceWindowOnly,
        }, { showErrorToast: false });
      if (data) {
        // Configure rollout strategy if not immediate
        if (rolloutStrategy !== "immediate" && data.id) {
          await apiClient.post(`/deployments/${data.id}/rollout`, {
              strategy: rolloutStrategy,
              config: rolloutConfig,
            }, { showErrorToast: false });
        }
        onCreated();
        onOpenChange(false);
        resetForm();
      }
    } catch (e) {
      console.error("Failed to create deployment:", e);
    } finally {
      setLoading(false);
    }
  }

  function resetForm() {
    setName("");
    setDescription("");
    setPackageVersionId("");
    setTargetType("all");
    setTargetId("");
    setChosenNode(null);
    setMode("required");
    setScheduledStart("");
    setScheduledEnd("");
    setMaintenanceWindowOnly(false);
    setRolloutStrategy("immediate");
    setRolloutConfig({});
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t("createDeployment.title")}</DialogTitle>
          <DialogDescription>{t("createDeployment.description")}</DialogDescription>
        </DialogHeader>

        <div className="space-y-4 py-4">
          <div className="space-y-2">
            <Label htmlFor="name">{t("common.name")} *</Label>
            <Input
              id="name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={t("createDeployment.namePlaceholder")}
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="description">{t("common.description")}</Label>
            <Textarea
              id="description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder={t("createDeployment.optional")}
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="package">{t("createDeployment.package")} *</Label>
            <Select value={packageVersionId} onValueChange={setPackageVersionId}>
              <SelectTrigger>
                <SelectValue placeholder={t("createDeployment.selectPackage")} />
              </SelectTrigger>
              <SelectContent>
                {packageVersions.map((pv) => (
                  <SelectItem key={pv.id} value={pv.id}>
                    {pv.display_name || pv.package_name} v{pv.version}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-2">
            <Label>{t("createDeployment.target")}</Label>
            <Select value={targetType} onValueChange={(v) => { setTargetType(v as any); setTargetId(""); setChosenNode(null); }}>
              <SelectTrigger>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">{t("createDeployment.targetAll")}</SelectItem>
                <SelectItem value="group">{t("createDeployment.targetGroup")}</SelectItem>
                <SelectItem value="node">{t("createDeployment.targetNode")}</SelectItem>
              </SelectContent>
            </Select>
          </div>

          {targetType === "group" && (
            <div className="space-y-2">
              <Label>{t("createDeployment.group")}</Label>
              <SearchSelect options={groupChoices} value={targetId || null} onChange={(id) => setTargetId(id ?? "")}
                label={t("createDeployment.group")} placeholder={t("searchSelect.placeholderGroup")}
                emptyText={groups ? undefined : t("common.loading")} />
            </div>
          )}

          {targetType === "node" && (
            <div className="space-y-2">
              <Label>{t("createDeployment.node")}</Label>
              <SearchSelect options={nodeOptions} value={targetId || null} label={t("createDeployment.node")}
                placeholder={t("searchSelect.placeholderNode")} onQuery={searchNodes} more={nodeHits?.more}
                emptyText={nodeHits ? undefined : t("common.loading")}
                onChange={(id) => { setTargetId(id ?? ""); setChosenNode(id ? nodeOptions.find((o) => o.id === id) ?? null : null); if (!id) searchNodes(""); }} />
            </div>
          )}

          <div className="space-y-2">
            <Label>{t("createDeployment.mode")}</Label>
            <Select value={mode} onValueChange={(v) => setMode(v as any)}>
              <SelectTrigger>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="required">{t("createDeployment.modeRequired")}</SelectItem>
                <SelectItem value="available">{t("createDeployment.modeAvailable")}</SelectItem>
                <SelectItem value="uninstall">{t("createDeployment.modeUninstall")}</SelectItem>
              </SelectContent>
            </Select>
          </div>

          {/* E5-05: Scheduling (optional) */}
          <div className="grid grid-cols-2 gap-4">
            <div className="space-y-2">
              <Label htmlFor="scheduledStart">{t("createDeployment.scheduledStart")}</Label>
              <Input
                id="scheduledStart"
                type="datetime-local"
                value={scheduledStart}
                onChange={(e) => setScheduledStart(e.target.value)}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="scheduledEnd">{t("createDeployment.scheduledEnd")}</Label>
              <Input
                id="scheduledEnd"
                type="datetime-local"
                value={scheduledEnd}
                onChange={(e) => setScheduledEnd(e.target.value)}
              />
            </div>
          </div>

          {/* Maintenance Window Only */}
          <div className="flex items-center space-x-2">
            <input
              type="checkbox"
              id="maintenanceWindowOnly"
              checked={maintenanceWindowOnly}
              onChange={(e) => setMaintenanceWindowOnly(e.target.checked)}
              className="rounded"
            />
            <Label htmlFor="maintenanceWindowOnly" className="text-sm font-normal">
              {t("createDeployment.maintenanceWindowOnly")}
            </Label>
          </div>

          {/* E9: Rollout Strategy */}
          <div className="space-y-2">
            <Label>{t("createDeployment.strategy")}</Label>
            <Select value={rolloutStrategy} onValueChange={(v) => { setRolloutStrategy(v as any); setRolloutConfig({}); }}>
              <SelectTrigger>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="immediate">{t("createDeployment.strategyImmediate")}</SelectItem>
                <SelectItem value="staged">{t("createDeployment.strategyStaged")}</SelectItem>
                <SelectItem value="canary">{t("createDeployment.strategyCanary")}</SelectItem>
                <SelectItem value="percentage">{t("createDeployment.strategyPercentage")}</SelectItem>
              </SelectContent>
            </Select>
          </div>

          {/* Rollout Config based on strategy */}
          {rolloutStrategy === "staged" && (
            <div className="grid grid-cols-2 gap-4 pl-4 border-l-2 border-border">
              <div className="space-y-2">
                <Label>{t("createDeployment.waveSize")}</Label>
                <Input
                  type="number"
                  value={rolloutConfig.wave_size || 10}
                  onChange={(e) => setRolloutConfig({ ...rolloutConfig, wave_size: parseInt(e.target.value) })}
                  min={1}
                />
              </div>
              <div className="space-y-2">
                <Label>{t("createDeployment.waveDelay")}</Label>
                <Input
                  type="number"
                  value={rolloutConfig.wave_delay_minutes || 60}
                  onChange={(e) => setRolloutConfig({ ...rolloutConfig, wave_delay_minutes: parseInt(e.target.value) })}
                  min={1}
                />
              </div>
              <div className="space-y-2 col-span-2">
                <Label>{t("createDeployment.successThreshold")}</Label>
                <Input
                  type="number"
                  value={rolloutConfig.success_threshold_percent || 90}
                  onChange={(e) => setRolloutConfig({ ...rolloutConfig, success_threshold_percent: parseInt(e.target.value) })}
                  min={0}
                  max={100}
                />
              </div>
            </div>
          )}

          {rolloutStrategy === "canary" && (
            <div className="grid grid-cols-2 gap-4 pl-4 border-l-2 border-border">
              <div className="space-y-2">
                <Label>{t("createDeployment.canaryCount")}</Label>
                <Input
                  type="number"
                  value={rolloutConfig.canary_count || 1}
                  onChange={(e) => setRolloutConfig({ ...rolloutConfig, canary_count: parseInt(e.target.value) })}
                  min={1}
                />
              </div>
              <div className="space-y-2">
                <Label>{t("createDeployment.canaryDuration")}</Label>
                <Input
                  type="number"
                  value={rolloutConfig.canary_duration_hours || 24}
                  onChange={(e) => setRolloutConfig({ ...rolloutConfig, canary_duration_hours: parseInt(e.target.value) })}
                  min={1}
                />
              </div>
              <div className="col-span-2 flex items-center space-x-2">
                <input
                  type="checkbox"
                  id="autoProceed"
                  checked={rolloutConfig.auto_proceed || false}
                  onChange={(e) => setRolloutConfig({ ...rolloutConfig, auto_proceed: e.target.checked })}
                  className="rounded"
                />
                <Label htmlFor="autoProceed" className="text-sm font-normal">
                  {t("createDeployment.autoProceed")}
                </Label>
              </div>
            </div>
          )}

          {rolloutStrategy === "percentage" && (
            <div className="grid grid-cols-3 gap-4 pl-4 border-l-2 border-border">
              <div className="space-y-2">
                <Label>{t("createDeployment.initialPercent")}</Label>
                <Input
                  type="number"
                  value={rolloutConfig.initial_percent || 10}
                  onChange={(e) => setRolloutConfig({ ...rolloutConfig, initial_percent: parseInt(e.target.value) })}
                  min={1}
                  max={100}
                />
              </div>
              <div className="space-y-2">
                <Label>{t("createDeployment.incrementPercent")}</Label>
                <Input
                  type="number"
                  value={rolloutConfig.increment_percent || 20}
                  onChange={(e) => setRolloutConfig({ ...rolloutConfig, increment_percent: parseInt(e.target.value) })}
                  min={1}
                  max={100}
                />
              </div>
              <div className="space-y-2">
                <Label>{t("createDeployment.stepDelay")}</Label>
                <Input
                  type="number"
                  value={rolloutConfig.step_delay_hours || 4}
                  onChange={(e) => setRolloutConfig({ ...rolloutConfig, step_delay_hours: parseInt(e.target.value) })}
                  min={1}
                />
              </div>
            </div>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t("common.cancel")}
          </Button>
          <Button onClick={handleSubmit} disabled={loading || !name || !packageVersionId}>
            {loading && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
            {t("createDeployment.submit")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
