"use client";
/* eslint-disable react/jsx-key -- fact rows are [label, value] tuples, not lists: Facts renders each value once in its own row */

import { useEffect, useState } from "react";
import { AlertTriangle, Check, Copy, ExternalLink, Info, Settings2 } from "lucide-react";
import { FactGroups, Section, StateText } from "@/components/ui/facts";
import { apiClient } from "@/lib/api-client";
import { copyText } from "@/lib/clipboard";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";

type Origin = "gpo" | "gpoProbable" | "localGpo" | "mdm" | "local" | "wua" | "unknown";

/** One policy value as the server translates it (backend/wu_policy_catalog.py) */
export interface UpdateClientSetting {
  id: string | null;
  group: "source" | "automatic" | "deferral" | "restart" | "access" | "delivery" | "other";
  key: string;
  name: string;
  value: number | string | null;
  origin: Origin;
  kind: "flag" | "enum" | "days" | "hours" | "hour" | "minutes" | "url" | "text" | "date" | "datetime" | "number" | "raw";
  registry: string;
  gpo: { name: string; path: string } | null;
  csp: string | null;
  legacyWin11: boolean;
  doc: string | null;
}

interface Warning {
  id: string;
  severity: "bad" | "warn" | "info";
  origins: Origin[];
  errors?: string[];
  /** updatesPaused: until when (ISO time) */
  until?: string;
}

interface UpdateService {
  name: string | null;
  serviceId: string | null;
  isDefaultAUService: boolean | null;
  isManaged: boolean | null;
  kind: "windowsUpdate" | "microsoftUpdate" | "wsus" | "store" | "other";
}

export interface UpdateClientView {
  available: boolean;
  requiredAgent?: string;
  source?: {
    kind: "wsus" | "configMgr" | "wufb" | "microsoftUpdate" | "windowsUpdate" | "other" | "unknown";
    url: string | null;
    defaultService: string | null;
    fallback: "none" | "dualScan" | "blocked" | null;
    classes: Record<string, "wsus" | "windowsUpdate"> | null;
    targetGroup: string | null;
  };
  warnings?: Warning[];
  services?: UpdateService[];
  settings?: UpdateClientSetting[];
  /** every value as the agent read it (policies, Settings app, Windows Update's own) for "Copy raw values" */
  rawValues?: { key: string; name: string; value: unknown; origin: string; registry: string }[];
  state?: {
    automaticUpdates: { serviceEnabled: boolean | null; notificationLevel: number | null; lastSearchSuccess: string | null; lastInstallSuccess: string | null } | null;
    /** Automatic updating as in effect (policies first, else the client's notification level); null without data */
    automaticUpdating: { state: string; setting: string; value: number; origin: string | null } | null;
    windowsServices: { name: string; installed: boolean; state: string | null; startType: string | null }[];
    deliveryOptimization: number | string | null;
    rebootPending: boolean | null;
    configMgrClient: boolean;
    wsusServer: boolean;
    groupPolicyObjects: string[];
    groupPolicyCacheRead: boolean;
    /** Windows Update for Business as Windows applies it (its policy state, agents from 0.9.53) */
    wufbApplied?: { configured?: boolean; dualScan?: boolean } | null;
  };
  os?: { name: string | null; build: number | null; displayVersion: string | null; edition: string | null };
  windows11?: boolean;
  /** The client policies Octofleet's last update search applied (Windows agents with UpdateSearchPolicy) */
  searchPolicy?: SearchPolicy | null;
}

export interface SearchPolicy {
  drivers_excluded: boolean;
  drivers_excluded_by: { policy: string; origin: "gpo" | "mdm" | null }[];
  online_blocked: boolean;
  blocked: boolean;
  scannedAt: string;
  /** a manual "Include drivers this time" search overrode the driver policies */
  drivers_this_time?: boolean;
}

/** What Octofleet's own search applied: drivers excluded (by which policy and origin), online blocked, or no
 *  search at all - one line each, the blocked search in red */
export function SearchPolicyText({ policy }: { policy: SearchPolicy }) {
  const { t } = useI18n();
  const u = (key: string, vars?: Record<string, string | number>) => t(`updateClient.${key}`, vars);
  const names = policy.drivers_excluded_by
    // the agent sees a value under the Policies key, not where it came from (domain, local GPO or reg add):
    // "Group Policy" without "(domain)"
    .map((e) => `${u(`searchPolicy.policies.${e.policy}`)}${e.origin
      ? ` · ${u(e.origin === "gpo" ? "searchPolicy.originGpo" : `origins.${e.origin}`)}` : ""}`).join("; ");
  return (
    <ul data-testid="update-client-search-policy" className="space-y-0.5" title={u("searchPolicy.asOf", { time: formatDateTime(policy.scannedAt) })}>
      {policy.blocked && <li data-policy="blocked"><StateText tone="bad">{u("searchPolicy.blocked")}</StateText></li>}
      <li data-policy={policy.drivers_excluded ? "driversExcluded" : "driversIncluded"}>
        {policy.drivers_excluded ? u("searchPolicy.driversExcluded", { policies: names || "-" })
          : policy.drivers_this_time && names ? `${u("searchPolicy.driversExcluded", { policies: names })} - ${u("searchPolicy.includedThisTime")}`
          : u("searchPolicy.driversIncluded")}
      </li>
      {policy.online_blocked && !policy.blocked && <li data-policy="onlineBlocked">{u("searchPolicy.onlineBlocked")}</li>}
    </ul>
  );
}

const GROUPS = ["source", "automatic", "deferral", "restart", "access", "delivery", "other"] as const;
/** the update classes in the order of the Group Policy "Specify source service for specific classes of Windows Updates" */
const CLASS_ORDER: string[] = ["feature", "quality", "driver", "other"];

type Row = [label: string, value: React.ReactNode, labelTitle?: string];

/** FactGroup's look (small title in capitals, label-value rows, rows without a value left out), but values
 *  wrap instead of being cut off: URLs, setting meanings and GPO names matter in full in two columns, and
 *  `FactGroup wrap` widens the label column to 22 rem, which leaves a half-width column no room for the value */
function SettingGroup({ title, items, empty }: { title: string; items: Row[]; empty?: string }) {
  const rows = items.filter(([, v]) => v !== null && v !== undefined && v !== "" && v !== false);
  if (rows.length === 0 && !empty) return null;
  return (
    <div className="min-w-0">
      <h3 className="mb-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">{title}</h3>
      {rows.length === 0 && <p className="border-y py-1.5 text-sm text-muted-foreground">{empty}</p>}
      <dl className="grid border-t">
        {rows.map(([label, value, labelTitle], i) => (
          <div key={`${label}-${i}`} className="grid grid-cols-[11rem_minmax(0,1fr)] items-baseline gap-x-3 border-b py-1.5 text-sm">
            <dt className="break-words text-muted-foreground" title={labelTitle}>{label}</dt>
            <dd className="min-w-0 break-words">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

/** The Updates tab's *Update client* section (Windows): where the Windows Update client searches, the policies
 *  with their Group Policy / Intune names, meanings and origin, and the client's state - warnings first. */
export function NodeUpdateClient({ nodeId }: { nodeId: string }) {
  const { t } = useI18n();
  const [view, setView] = useState<UpdateClientView | null | undefined>(undefined);
  useEffect(() => {
    apiClient.get<{ data: UpdateClientView }>(`/inventory/update-client/${encodeURIComponent(nodeId)}`, { showErrorToast: false })
      .then((res) => setView(res?.data ?? null))
      .catch(() => setView(null));
  }, [nodeId]);
  if (view === undefined) return null;
  const u = (key: string, vars?: Record<string, string | number>) => t(`updateClient.${key}`, vars);

  return (
    <Section id="update-client" title={u("title")} icon={Settings2}>
      <div data-testid="node-update-client" className="space-y-8">
        {view === null ? <p className="text-sm text-muted-foreground">{u("notLoaded")}</p>
          : !view.available ? <p className="text-sm text-muted-foreground">{u("needsAgent", { version: view.requiredAgent ?? "" })}</p>
          : <UpdateClientBody view={view} />}
      </div>
    </Section>
  );
}

function UpdateClientBody({ view }: { view: UpdateClientView }) {
  const { t } = useI18n();
  const u = (key: string, vars?: Record<string, string | number>) => t(`updateClient.${key}`, vars);
  const origin = (o: Origin) => u(`origins.${o}`);
  const source = view.source!;
  const state = view.state!;
  const settings = view.settings ?? [];
  const services = view.services ?? [];

  function valueText(s: UpdateClientSetting): string {
    const v = s.value;
    if (v === null || v === undefined || v === "") return "-";
    switch (s.kind) {
      case "enum": return u(`values.${s.id}.${v}`);
      case "flag": return u(`flag.${v}`);
      case "days": return u("units.days", { n: v });
      case "hours": return u("units.hours", { n: v });
      case "minutes": return u("units.minutes", { n: v });
      case "hour": return `${String(v).padStart(2, "0")}:00`;
      case "datetime": return u("until", { time: formatDateTime(String(v)) });
      default: return String(v);
    }
  }
  const settingName = (s: UpdateClientSetting) => (s.id ? u(`settings.${s.id}`) : s.name);
  /** the raw names behind a row: registry value, Group Policy with its folder, CSP node */
  const rawNames = (s: UpdateClientSetting) => [
    `${u("registry")}: ${s.registry}`,
    s.gpo ? `${u("groupPolicy")}: ${s.gpo.path} > ${s.gpo.name}` : null,
    s.csp ? `${u("csp")}: ${s.csp}` : null,
    s.legacyWin11 ? u("legacyHint") : null,
  ].filter(Boolean).join("\n");

  // Every value the agent read, as text for a ticket or support: registry path = value (origin)
  const [copiedRaw, setCopiedRaw] = useState(false);
  const copyRaw = async () => {
    const lines = (view.rawValues ?? []).map((r) => `${r.registry} = ${r.value === null || r.value === undefined ? "" : String(r.value)} (${r.origin})`);
    if (await copyText(lines.join("\n") + "\n")) {
      setCopiedRaw(true);
      setTimeout(() => setCopiedRaw(false), 1500);
    }
  };

  const sourceText = [
    source.kind === "other" ? u("sourceKinds.other", { name: source.defaultService ?? "?" }) : u(`sourceKinds.${source.kind}`, { url: source.url ?? "?" }),
    source.fallback ? u(`fallback.${source.fallback}`) : null,
  ].filter(Boolean).join(" - ");
  // one class per line, in Windows' order; WSUS and Windows Update told apart by colour as well as by name
  const order = (c: string) => (CLASS_ORDER.indexOf(c) + 1) || 99;
  const classEntries = Object.entries(source.classes ?? {}).sort(([a], [b]) => order(a) - order(b));
  const classes = classEntries.length > 0 ? (
    <dl data-testid="update-client-class-sources" className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-0.5">
      {classEntries.map(([c, s]) => (
        <div key={c} className="contents" data-class={c} data-source={s}>
          <dt className="text-muted-foreground">{u(`classes.${c}`)}</dt>
          <dd className={s === "wsus" ? "text-sky-600 dark:text-sky-400" : "text-violet-600 dark:text-violet-400"}>{u(`classSources.${s}`)}</dd>
        </div>
      ))}
    </dl>
  ) : null;
  // Windows reports "dual scan" in its policy state also when the source per update class mixes WSUS and
  // Windows Update - that is configured, not the old dual scan
  const mixedClasses = classEntries.some(([, s]) => s === "wsus") && classEntries.some(([, s]) => s === "windowsUpdate");
  const au = state.automaticUpdates;
  const updating = state.automaticUpdating ?? null;

  return (
    <>
      {(view.warnings ?? []).length > 0 && (
        <ul data-testid="update-client-warnings" className="space-y-1.5">
          {(view.warnings ?? []).map((w) => (
            <li key={w.id} data-warning={w.id}
              className={`flex items-start gap-2 text-sm ${w.severity === "bad" ? "font-medium text-red-500" : w.severity === "warn" ? "text-amber-500" : "text-muted-foreground"}`}>
              {w.severity === "info" ? <Info className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                : <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />}
              <span>{u(`warnings.${w.id}`, {
                origin: w.origins.map(origin).join(" / ") || u("origins.unknown"),
                errors: (w.errors ?? []).join("; "),
                until: w.until ? formatDateTime(w.until) : "",
              })}</span>
            </li>
          ))}
        </ul>
      )}

      <FactGroups>
        <SettingGroup title={u("whereItSearches")} items={[
          [u("source"), <span data-testid="update-client-source">{sourceText}</span>],
          [u("octofleetSearch"), view.searchPolicy ? <SearchPolicyText policy={view.searchPolicy} /> : null],
          [u("targetGroup"), source.targetGroup],
          [u("perClass"), classes],
          [u("services"), services.length > 0 ? (
            <ol className="space-y-0.5">
              {services.map((s, i) => (
                <li key={`${s.serviceId}-${i}`}>
                  {s.name ?? s.serviceId ?? "?"}
                  {(s.isDefaultAUService || s.isManaged) && (
                    <span className="text-muted-foreground"> ({[s.isDefaultAUService ? u("default") : null, s.isManaged ? u("managed") : null].filter(Boolean).join(", ")})</span>
                  )}
                </li>
              ))}
            </ol>
          ) : null],
        ]} />
        <SettingGroup title={u("state")} items={[
          // one answer for the switch: the effective state with where it is set (never ServiceEnabled, which
          // only says the components are there - it was "Enabled" next to "turned off by policy")
          [u("automaticUpdating"), updating ? (
            <span data-testid="update-client-automatic-updating"
              title={au?.notificationLevel !== null && au?.notificationLevel !== undefined
                ? `${u("notificationLevel")}: ${u(`notificationLevels.${au.notificationLevel}`)}` : undefined}>
              <StateText tone={updating.state === "off" ? "bad" : undefined}>{u(`updatingStates.${updating.state}`)}</StateText>
              {updating.origin && <span className="text-muted-foreground"> - {u("setBy", { origin: origin(updating.origin as Origin) })}</span>}
            </span>
          ) : null],
          [u("lastSearch"), au ? (au.lastSearchSuccess ? formatDateTime(au.lastSearchSuccess) : u("never")) : null],
          [u("lastInstall"), au ? (au.lastInstallSuccess ? formatDateTime(au.lastInstallSuccess) : u("never")) : null],
          [u("clientServices"), state.windowsServices.length > 0 ? (
            <ul className="space-y-0.5">
              {state.windowsServices.map((s) => (
                <li key={s.name}>
                  <span className="font-mono text-xs">{s.name}</span>{" "}
                  {s.installed ? (
                    <StateText tone={s.startType === "Disabled" ? "bad" : undefined}>
                      {u("serviceState", { state: s.state ?? "?", startType: s.startType ?? "?" })}
                    </StateText>
                  ) : <span className="text-muted-foreground">{u("notInstalled")}</span>}
                </li>
              ))}
            </ul>
          ) : null],
          [u("components"), au?.serviceEnabled === null || au?.serviceEnabled === undefined ? null
            : au.serviceEnabled ? u("componentsAvailable") : <StateText tone="bad">{u("componentsMissing")}</StateText>],
          [u("deliveryOptimization"), state.deliveryOptimization === null ? u("notSet")
            : typeof state.deliveryOptimization === "number" && [0, 1, 2, 3, 99, 100].includes(state.deliveryOptimization)
              ? u(`values.doDownloadMode.${state.deliveryOptimization}`) : String(state.deliveryOptimization)],
          [u("rebootPending"), state.rebootPending === null ? null
            : <StateText tone={state.rebootPending ? "warn" : undefined}>{state.rebootPending ? t("common.yes") : t("common.no")}</StateText>],
          [u("configMgr"), state.configMgrClient ? u("configMgrManages") : t("common.no")],
          [u("wufbApplied"), state.wufbApplied && state.wufbApplied.configured !== undefined ? (
            <span data-testid="update-client-wufb-applied">
              {state.wufbApplied.configured ? u("wufbConfigured") : u("wufbNotConfigured")}
              {state.wufbApplied.dualScan && (source.classes
                ? <span className="text-muted-foreground"> · {u(mixedClasses ? "wufbMixedSources" : "wufbClassSources")}</span>
                : <StateText tone="warn"> · {u("wufbDualScan")}</StateText>)}
            </span>
          ) : null],
          [u("wsusServer"), state.wsusServer ? u("wsusServerYes") : null],
          [u("operatingSystem"), view.os?.name ? [view.os.name, view.os.displayVersion, view.os.build ? `(${view.os.build})` : null].filter(Boolean).join(" ") : null],
          [u("gpos"), state.groupPolicyObjects.length > 0 ? state.groupPolicyObjects.join(", ") : null],
        ]} />
      </FactGroups>

      <div className="space-y-2" data-testid="update-client-policies">
        <div className="flex items-center justify-between gap-4">
          <h3 className="text-sm font-semibold">{u("policies")}</h3>
          {(view.rawValues ?? []).length > 0 && (
            <button type="button" onClick={copyRaw} data-testid="update-client-copy-raw" title={u("copyRawHelp")}
              className="flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs text-muted-foreground hover:text-foreground">
              {copiedRaw ? <Check className="h-3.5 w-3.5" aria-hidden="true" /> : <Copy className="h-3.5 w-3.5" aria-hidden="true" />}
              {copiedRaw ? u("copiedRaw", { count: view.rawValues!.length }) : u("copyRaw")}
            </button>
          )}
        </div>
        {settings.length === 0 ? <p className="text-sm text-muted-foreground">{u("noPolicies")}</p> : (
          <FactGroups>
            {GROUPS.map((g) => {
              const rows = settings.filter((s) => s.group === g);
              // Every group in its place on every node (a missing group moved the next ones to the
              // other column): an empty one says so; only "other values" is left out when empty
              if (rows.length === 0 && g === "other") return null;
              return (
                <SettingGroup key={g} title={u(`groups.${g}`)} empty={u("groupNotSet")} items={rows.map((s): Row => [
                  settingName(s),
                  <span data-setting={s.id ?? s.name} data-origin={s.origin}>
                    {valueText(s)}
                    <span className="text-muted-foreground"> · {origin(s.origin)}</span>
                    {s.legacyWin11 && <span className={view.windows11 ? "text-amber-500" : "text-muted-foreground"}> · {u("legacy")}</span>}
                    {s.doc && (
                      <a href={s.doc} target="_blank" rel="noreferrer" className="ml-1 inline-flex align-middle text-muted-foreground hover:text-foreground"
                        aria-label={u("docs")} title={u("docs")}>
                        <ExternalLink className="h-3 w-3" aria-hidden="true" />
                      </a>
                    )}
                  </span>,
                  rawNames(s),
                ])} />
              );
            })}
          </FactGroups>
        )}
        {!state.groupPolicyCacheRead && settings.some((s) => s.origin === "gpoProbable") && (
          <p className="text-xs text-muted-foreground">{u("gpoCacheMissing")}</p>
        )}
      </div>

    </>
  );
}
