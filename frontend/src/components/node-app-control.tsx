"use client";
/* eslint-disable react/jsx-key -- fact rows are [label, value] tuples, not lists: Facts renders each value once in its own row */

import { FactGroup, StateText } from "@/components/ui/facts";
import { useI18n } from "@/lib/i18n-context";

/** As stored by the backend (security_hardening.py); null for agents that do not report it yet. */
export interface AppControlData {
  kernelMode: State;
  userMode: State;
  vulnerableDriverBlocklist: "on" | "off" | "unknown";
  /** "citool": names and flags; "files": ids of the active policy files only */
  policySource?: string | null;
  policies?: {
    policyId?: string | null;
    name?: string | null;
    version?: string | null;
    systemPolicy?: boolean | null;
    signed?: boolean | null;
    enforced?: boolean | null;
    supplemental?: boolean | null;
  }[] | null;
  error?: string | null;
}

export interface AppLockerData {
  collections: { type: string; state: State; mode?: string | null; ruleCount?: number | null }[];
  appIdSvc: "running" | "stopped" | "unknown";
  error?: string | null;
}

export interface VbsData {
  status: State;
  services: Record<string, State>;
  error?: string | null;
}

/** Process creation auditing (Security event 4688) and the process monitor's source; null: unknown */
export interface AuditData {
  processCreation: boolean | null;
  commandLine: boolean | null;
  processMonitorSource: "audit4688" | "processTrace" | "wmi" | null;
}

type State = "enforced" | "audit" | "off" | "on" | "running" | "notRunning" | "unknown";

const GOOD = new Set(["enforced", "running", "on"]);
const PARTIAL = new Set(["audit", "notRunning"]);
const VBS_SERVICES = ["credentialGuard", "hvci", "systemGuard"];

/** A state as coloured text: good green, partial amber, off plain, unknown muted */
function State({ state }: { state: string | undefined }) {
  const { t } = useI18n();
  const value = state || "unknown";
  if (value === "unknown" || !(GOOD.has(value) || PARTIAL.has(value) || value === "off")) {
    return <span className="text-muted-foreground">{t("nodeDetail.hardening.state.unknown")}</span>;
  }
  return <StateText tone={GOOD.has(value) ? "good" : PARTIAL.has(value) ? "warn" : undefined}>{t(`nodeDetail.hardening.state.${value}`)}</StateText>;
}

/** App Control for Business (WDAC), AppLocker and virtualization-based security of a Windows node
 *  (display only), as groups of rows; one line when the agent reports none of them */
export function NodeAppControl({ appControl, appLocker, vbs, audit }: {
  appControl?: AppControlData | null;
  appLocker?: AppLockerData | null;
  vbs?: VbsData | null;
  audit?: AuditData | null;
}) {
  const { t } = useI18n();
  if (!appControl && !appLocker && !vbs && !audit) {
    return <p className="text-sm text-muted-foreground">{t("nodeDetail.hardening.notReported")}</p>;
  }
  const policies = appControl?.policies ?? null;
  const appLockerActive = appLocker?.collections.some((c) => c.state === "enforced" || c.state === "audit");
  const probeFailed = (error?: string | null): [string, React.ReactNode][] =>
    error ? [[t("common.status"), <span className="text-muted-foreground" title={error}>{t("nodeDetail.hardening.probeFailed")}</span>]] : [];
  // What the agent did not report: one line after the groups (style guide rule 7), not a group per source
  // with a "No data" row
  const missing = [
    !appControl && t("nodeDetail.hardening.appControl"),
    !appLocker && "AppLocker", // i18n-ignore
    !vbs && t("nodeDetail.hardening.vbs"),
    !audit && t("nodeDetail.hardening.audit.title"),
  ].filter(Boolean) as string[];
  // One group under another, full width, with full policy and rule names: they are compared between
  // nodes, often from screenshots, where a cut-off name with a tooltip does not help
  return (
    <div className="space-y-9" data-testid="app-control-groups">
      {appControl && <FactGroup wrap title={t("nodeDetail.hardening.appControl")} items={[
        [t("nodeDetail.hardening.kernelMode"), <State state={appControl.kernelMode} />],
        [t("nodeDetail.hardening.userMode"), <State state={appControl.userMode} />],
        [t("nodeDetail.hardening.driverBlocklist"), <span title="VulnerableDriverBlocklistEnable"><State state={appControl.vulnerableDriverBlocklist} /></span>], // i18n-ignore
        [`${t("nodeDetail.hardening.activePolicies")}${policies ? ` (${policies.length})` : ""}`,
          policies === null ? <span className="text-muted-foreground">{t("nodeDetail.hardening.state.unknown")}</span>
            : policies.length === 0 ? t("common.none") : null],
        ...(policies ?? []).map((p): [string, React.ReactNode] => [
          p.name || p.policyId || "-",
          [p.version,
           p.systemPolicy ? t("nodeDetail.hardening.systemPolicy") : null,
           p.supplemental === true ? t("nodeDetail.hardening.supplemental") : null,
           p.supplemental === false && !p.systemPolicy ? t("nodeDetail.hardening.base") : null,
           p.signed ? t("nodeDetail.hardening.signed") : null,
           p.enforced === false ? t("nodeDetail.hardening.notEnforced") : null].filter(Boolean).join(" · ") || "-",
        ]),
        ...(appControl.policySource === "files" && (policies?.length ?? 0) > 0
          ? [["", <span className="text-xs text-muted-foreground">{t("nodeDetail.hardening.policyFilesOnly")}</span>] as [string, React.ReactNode]] : []),
        ...probeFailed(appControl.error),
      ]} />}
      {appLocker && <FactGroup wrap title="AppLocker" items={[ // i18n-ignore
        ...appLocker.collections.map((c): [string, React.ReactNode] => [
          t(`nodeDetail.hardening.collection.${c.type}`),
          <span title={c.mode ? `EnforcementMode = ${c.mode}` : undefined}>{/* i18n-ignore */}
            <State state={c.state} />
            {(c.ruleCount ?? 0) > 0 && <span className="text-muted-foreground"> · {t("nodeDetail.hardening.rules", { count: c.ruleCount ?? 0 })}</span>}
          </span>,
        ]),
        [t("nodeDetail.hardening.appIdSvc"), appLocker.appIdSvc === "running" ? <StateText tone="good">{t("common.active")}</StateText>
          : appLocker.appIdSvc === "stopped"
            ? <StateText tone={appLockerActive ? "warn" : undefined}>{t("common.inactive")}{appLockerActive ? ` – ${t("nodeDetail.hardening.appIdSvcStopped")}` : ""}</StateText>
            : <State state="unknown" />],
        ...probeFailed(appLocker.error),
      ]} />}
      {vbs && <FactGroup wrap title={t("nodeDetail.hardening.vbs")} items={[
        [t("nodeDetail.hardening.vbsStatus"), <State state={vbs.status} />],
        ...VBS_SERVICES.map((service): [string, React.ReactNode] => [t(`nodeDetail.hardening.service.${service}`), <State state={vbs.services?.[service]} />]),
        ...probeFailed(vbs.error),
      ]} />}
      {/* process creation auditing (4688) and where the process monitor gets its events from */}
      {audit && <div data-testid="node-audit" className="min-w-0">
        <FactGroup wrap title={t("nodeDetail.hardening.audit.title")} items={[
          [t("nodeDetail.hardening.audit.processCreation"),
            <span title="Audit Process Creation (4688)"><State state={audit.processCreation === true ? "on" : audit.processCreation === false ? "off" : "unknown"} /></span>], // i18n-ignore
          [t("nodeDetail.hardening.audit.commandLine"),
            <span title="ProcessCreationIncludeCmdLine_Enabled"><State state={audit.commandLine === true ? "on" : audit.commandLine === false ? "off" : "unknown"} /></span>], // i18n-ignore
          [t("nodeDetail.hardening.audit.source"), <>
            {audit.processMonitorSource ? t(`nodeDetail.hardening.audit.sources.${audit.processMonitorSource}`) : t("nodeDetail.hardening.audit.sources.off")}
            {audit.processMonitorSource && audit.processMonitorSource !== "audit4688" && (
              <span className="text-muted-foreground"> · {t("nodeDetail.hardening.audit.hint")}</span>
            )}
          </>],
        ]} />
      </div>}
      {missing.length > 0 && (
        <p className="text-sm text-muted-foreground" data-testid="app-control-missing">
          {t("nodeDetail.hardening.notReportedSome", { names: missing.join(", ") })}
        </p>
      )}
    </div>
  );
}
