"use client";
// Admin -> Agents: the agent releases this server serves (from the admin's agent-releases folder or the
// release mirror) and the mirror's state, with its switch and interval and "Check now" (settings:write).
// Backend: agent_mirror.py. AGENT_RELEASE_MIRROR=off on the server wins over the switch.
import { useCallback, useEffect, useState } from "react";
import { LoaderCircle, Package, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { Button } from "@/components/ui/button";
import { Facts, Section, StateText } from "@/components/ui/facts";
import { SELECT_FIELD } from "@/components/ui/form-field";

interface Served { version: string; source?: "admin" | "mirror"; since?: string | null }

export interface MirrorSetting { enabled: boolean; interval_hours: number }

export interface AgentReleaseStatus {
  /** what applies: the setting, unless AGENT_RELEASE_MIRROR=off (env_off) */
  enabled: boolean;
  env_off: boolean;
  setting: MirrorSetting;
  interval_hours_choices: number[];
  repository: string;
  publisher: string;
  served: { zip: Served | null; msi: Served | null; linux: Served | null };
  mirror: {
    checked_at: string | null;
    succeeded_at: string | null;
    running: boolean;
    error: string | null;
    notes: string | null;
    retry_after: string | null;
    failing_since: string | null;
    failed_checks: number;
    next_check_at: string | null;
    held: { package: string; version: string; file: string; size: number }[];
  };
  github: { version: string | null; published_at: string | null; newer_than_served: ("zip" | "msi")[] };
}

const SLOW_MS = 30_000;
const RUNNING_MS = 5_000;

export function AgentReleases() {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const [status, setStatus] = useState<AgentReleaseStatus | null>(null);
  const [starting, setStarting] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    const s = await apiClient.get<AgentReleaseStatus>("/admin/agent-releases", { showErrorToast: false });
    if (s) setStatus(s);
  }, []);

  // every 30 s while the page is visible; every 5 s while a check runs
  const running = !!status?.mirror.running;
  useEffect(() => {
    const first = setTimeout(load, 0);
    const timer = setInterval(() => { if (document.visibilityState === "visible") load(); }, running ? RUNNING_MS : SLOW_MS);
    return () => { clearTimeout(first); clearInterval(timer); };
  }, [load, running]);

  const checkNow = async () => {
    setStarting(true);
    setNotice(null);
    try {
      const r = await apiClient.post<{ started: boolean; reason: string | null; status: AgentReleaseStatus }>("/admin/agent-releases/check", {});
      if (r?.status) setStatus(r.status);
      if (r && !r.started && r.reason) setNotice(t(`agentReleases.notStarted.${r.reason}`));
      if (r?.started) setStatus((s) => s && { ...s, mirror: { ...s.mirror, running: true } });
    } finally {
      setStarting(false);
    }
  };

  const saveSetting = async (change: Partial<MirrorSetting>) => {
    setSaving(true);
    setNotice(null);
    const res = await apiClient.request<{ status: AgentReleaseStatus }>("/admin/agent-releases/setting", {
      method: "PUT", body: JSON.stringify(change), headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    setSaving(false);
    if (res.ok && res.data?.status) {
      setStatus(res.data.status);
      toast.success(t("agentReleases.saved"));
    } else {
      toast.error(t("agentReleases.saveFailed"), { description: res.error ?? undefined });
    }
  };

  if (!status) return null;
  const { served, mirror, github } = status;
  const canEdit = hasPermission("settings:write");
  const setting = status.setting ?? { enabled: status.enabled, interval_hours: 1 };
  const choices = status.interval_hours_choices ?? [1, 6, 24, 168];
  const heldVersions = mirror.held.map((h) => `${t(`agentReleases.${h.package === "zip" ? "zip" : "msi"}`)} ${h.version}`).join(", ");
  const time = (value: string | null) => value ? formatDateTime(value) : "-";
  const source = (s: Served | null) => s?.source ? ` · ${t(`agentReleases.source.${s.source}`)}` : "";
  const servedText = (s: Served | null) => s ? `${s.version}${source(s)}` : <span className="text-muted-foreground">{t("agentReleases.none")}</span>;

  const offText = status.env_off ? t("agentReleases.envOff") : heldVersions
    ? t("agentReleases.offServing", { versions: heldVersions }) : t("agentReleases.mirrorOff");
  const mirrorValue = !status.enabled
    ? <span className="text-muted-foreground" data-testid="agent-mirror-off">{offText}</span>
    : mirror.running
      ? <span className="inline-flex items-center gap-1.5"><LoaderCircle className="size-3.5 animate-spin" aria-hidden="true" />{t("agentReleases.checking")}</span>
      : mirror.failed_checks > 0 && mirror.failing_since
        ? <span title={mirror.error ?? undefined} data-testid="agent-mirror-unreachable"><StateText tone="warn">{t(mirror.failed_checks === 1 ? "agentReleases.unreachableOne" : "agentReleases.unreachable", {
            since: time(mirror.failing_since), count: mirror.failed_checks, next: time(mirror.next_check_at) })}</StateText></span>
      : mirror.error
        ? <span title={mirror.error}><StateText tone="bad">{t("agentReleases.failed", { time: mirror.checked_at ? formatDateTime(mirror.checked_at) : "-" })}</StateText>
            <span className="text-muted-foreground"> · {mirror.error}</span></span>
        : mirror.checked_at
          ? <span title={mirror.notes ?? undefined}>{t("agentReleases.checked", { time: formatDateTime(mirror.checked_at) })}
              {mirror.notes && <span className="text-muted-foreground"> · {t("agentReleases.crlNotChecked")}</span>}
              {mirror.next_check_at && <span className="text-muted-foreground"> · {t("agentReleases.nextCheck", { time: formatDateTime(mirror.next_check_at) })}</span>}</span>
          : <span className="text-muted-foreground">{t("agentReleases.notCheckedYet")}</span>;

  // shown only when known: GitHub has a newer version than this server serves (mirror off or failing)
  const behind = github.version && github.newer_than_served.length > 0
    ? <StateText tone="warn">{t("agentReleases.githubNewer", {
        version: github.version,
        served: github.newer_than_served.map((p) => served[p]?.version ?? t("agentReleases.none")).filter((v, i, a) => a.indexOf(v) === i).join(" / "),
      })}</StateText>
    : github.version ? `v${github.version}` : null;

  // "Check now" stays visible when the mirror is off, disabled with the reason
  const checkDisabledReason = status.env_off ? t("agentReleases.notStarted.off")
    : !status.enabled ? t("agentReleases.notStarted.disabled") : null;

  const controls = (
    <span className="flex flex-wrap items-center gap-x-4 gap-y-1">
      <label className="inline-flex items-center gap-2" title={status.env_off ? t("agentReleases.envOff") : undefined}>
        <button type="button" role="switch" aria-checked={status.enabled} data-testid="agent-mirror-switch"
          aria-label={t("agentReleases.switchLabel")}
          disabled={!canEdit || status.env_off || saving} aria-busy={saving || undefined}
          onClick={() => saveSetting({ enabled: !setting.enabled })}
          className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50 ${status.enabled ? "border-primary bg-primary" : "border-border bg-muted"}`}>
          <span aria-hidden="true" className={`inline-block size-3.5 rounded-full bg-background shadow transition-transform ${status.enabled ? "translate-x-4" : "translate-x-0.5"}`} />
        </button>
        <span>{status.enabled ? t("agentReleases.on") : t("agentReleases.off")}</span>
      </label>
      <label className="inline-flex items-center gap-2">
        <span className="text-muted-foreground">{t("agentReleases.interval")}</span>
        <select value={setting.interval_hours} data-testid="agent-mirror-interval" className={SELECT_FIELD}
          disabled={!canEdit || status.env_off || saving}
          onChange={(e) => saveSetting({ interval_hours: Number(e.target.value) })}>
          {choices.map((h) => <option key={h} value={h}>{t(`agentReleases.every.${h}`)}</option>)}
        </select>
      </label>
    </span>
  );

  return (
    <Section title={t("agentReleases.title")} icon={Package} testId="agent-releases"
      action={canEdit ? (
        <span className="flex items-center gap-3">
          {(notice || checkDisabledReason) && <span className="text-sm text-muted-foreground" data-testid="agent-mirror-check-reason">{notice ?? checkDisabledReason}</span>}
          <Button size="sm" variant="outline" onClick={checkNow} disabled={starting || mirror.running || !!checkDisabledReason}
            title={checkDisabledReason ?? undefined} data-testid="agent-mirror-check-now">
            {starting || mirror.running ? <LoaderCircle className="animate-spin" aria-hidden="true" /> : <RefreshCw aria-hidden="true" />}
            {t("agentReleases.checkNow")}
          </Button>
        </span>
      ) : undefined}>
      <Facts columns={2} items={[
        [t("agentReleases.zip"), servedText(served.zip)],
        [t("agentReleases.msi"), servedText(served.msi)],
        [t("agentReleases.linux"), servedText(served.linux)],
        [t("agentReleases.github"), behind],
      ]} />
      {/* the mirror's switch and its state in full width: the state line is read in full, a screenshot has no hover text */}
      <div className="-mt-px">
        <Facts items={[
          [t("agentReleases.mirrorSetting"), controls],
          [t("agentReleases.mirror"), mirrorValue],
        ]} />
      </div>
    </Section>
  );
}
