"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import type { LucideIcon } from "lucide-react";
import { CalendarClock, Database, FolderTree, Network, Radar, Send, Tags, ShieldCheck } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { useAuth } from "@/lib/auth-context";
import { formatDateTime } from "@/lib/format";
import { BackToSettings } from "@/components/ui/BackToSettings";
import { PageHeader } from "@/components/ui/PageHeader";
import { StateText } from "@/components/ui/facts";
import { Button } from "@/components/ui/button";
import { RefreshButton } from "@/components/ui/busy-button";
import { usePollWhile, useRunEnds } from "@/hooks/usePollWhile";
import { type Account } from "@/components/discovery/accounts-block";
import { MethodStatusBlock, adSourcesHref, dcReasonShort, methodName, methodPage, methodSummary, type MethodStatus } from "@/components/discovery/method-status";
import { type DataSources } from "@/components/discovery/data-sources-block";
import { type Rules } from "@/components/discovery/rules-block";
import { type EolOverride } from "@/components/discovery/eol";
import { type FingerprintSettings } from "@/components/discovery/fingerprint-block";
import { type ProbeSettings } from "@/components/discovery/probe-settings-block";
import { type IgnoreRule } from "@/components/discovery/ignore-rules-block";
import { ScanRunning, scanActive, type Source } from "@/components/discovery/sources-block";
import { LOADING, load, type Loaded } from "@/components/discovery/loaded";
import { More, SettingsCard } from "@/components/discovery/settings-layout";
import { HOST_KEYS_HREF, hostKeysCountsText, stoppedJobLinks, useHostKeysSummary } from "@/components/discovery/host-keys-block";
import { countKey } from "@/lib/plural";
import { ScheduleBlock } from "@/components/discovery/schedule-block";

type Translate = (key: string, vars?: Record<string, string | number>) => string;
/** A card's problem: amber (a warning, e.g. a DC skipped while another answered) or red (failed), one line */
type Problem = { tone: "warn" | "bad"; text: string; title?: string; href?: string } | null;

/** Old links to the sections of the one long page land on the page each section moved to */
export const MOVED_ANCHORS: Record<string, string> = {
  "#discovery-rules": "/settings/discovery/rules", "#discovery-ignore-rules": "/settings/discovery/ignore",
  "#discovery-eol": "/settings/discovery/eol", "#discovery-misses": "/settings/discovery/rules#discovery-misses",
  "#discovery-push": "/settings/discovery/push", "#discovery-probes": "/settings/discovery/probe",
  "#discovery-ad": "/settings/discovery/ad", "#discovery-source-form": "/settings/discovery/ad",
  "#discovery-neighbors": "/settings/discovery/neighbors", "#discovery-data": "/settings/discovery/reference",
  "#discovery-fingerprint": "/settings/discovery/probe", "#discovery-method-status": "/settings/discovery#status",
  "#discovery-known-hosts": "/settings/discovery/host-keys", "#discovery-agent-presence": "/settings/discovery/push#discovery-agent-presence",
};

const latest = (list: MethodStatus[]) => list.filter((s) => s.lastRunAt)
  .sort((a, b) => (b.lastRunAt ?? "").localeCompare(a.lastRunAt ?? ""))[0];

/** The red line of a card whose last run failed: short, the full error on its own page (and on hover), linked there */
function failedProblem(t: Translate, list: MethodStatus[]): Problem {
  const failed = list.filter((s) => !s.ok && s.lastError && !s.method.startsWith("addc:"));
  if (!failed.length) return null;
  return { tone: "bad", title: failed.map((s) => `${methodName(t, s)}: ${s.lastError}`).join("\n"),
    text: failed.length === 1 ? t("discovery.overview.failedOne", { method: methodName(t, failed[0]) })
      : t("discovery.overview.failedMany", { n: failed.length }),
    href: new Set(failed.map((s) => methodPage(s.method))).size === 1 ? methodPage(failed[0].method) : undefined };
}

/**
 * Settings -> Discovery: one card per method on one screen - on or off, the last run, its result in one line, one
 * amber or red line for a problem, and "Configure" to the method's own page. The discovery schedule (when each
 * method runs next) and the full status table follow.
 */
export default function DiscoverySettingsPage() {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  const o = (key: string, vars?: Record<string, string | number>) => t(`discovery.overview.${key}`, vars);
  const [status, setStatus] = useState<Loaded<MethodStatus[]>>(LOADING);
  const [sources, setSources] = useState<Source[] | null>(null);
  const [sshAccounts, setSshAccounts] = useState<number | null>(null);
  const [neighborGroups, setNeighborGroups] = useState<number | null>(null);
  const [probe, setProbe] = useState<ProbeSettings | null>(null);
  const [fingerprint, setFingerprint] = useState<FingerprintSettings | null>(null);
  const [push, setPush] = useState<boolean | null>(null);
  const [data, setData] = useState<DataSources | null>(null);
  const [rules, setRules] = useState<Rules | null>(null);
  const [ignore, setIgnore] = useState<{ rules: IgnoreRule[]; ignoredByHand?: number } | null>(null);
  const [eol, setEol] = useState<{ overrides: EolOverride[] } | null>(null);
  const hostKeys = useHostKeysSummary();
  const { hasPermission } = useAuth();

  // each card shows "-" until its own answer; a failed load leaves the card without numbers, never "off"
  const loadAll = async () => {
    const [methods, src, creds, policy, probes, fp, pushSettings, dataSources, ruleList, ignoreList, eolList] = await Promise.all([
      load("/discovery/status", (r: { methods: MethodStatus[] }) => r.methods),
      load("/discovery/sources", (r: { sources: Source[] }) => r.sources),
      load("/discovery/credentials", (r: { credentials: Account[] }) => r.credentials.filter((a) => a.kind === "ssh").length),
      load("/discovery/neighbor-groups", (r: { groupIds: string[] }) => r.groupIds.length),
      load("/discovery/probes", (r: ProbeSettings) => r),
      load("/discovery/fingerprint", (r: FingerprintSettings) => r),
      load("/client-push/settings", (r: { enabled: boolean }) => r.enabled),
      load("/discovery/data-sources", (r: DataSources) => r),
      load("/discovery/rules", (r: Rules) => r),
      load("/discovery/ignore-rules", (r: { rules: IgnoreRule[]; ignoredByHand?: number }) => r),
      load("/discovery/eol-overrides", (r: { overrides: EolOverride[] }) => r),
    ]);
    setStatus(methods); setSources(src.data); setSshAccounts(creds.data); setNeighborGroups(policy.data);
    setProbe(probes.data); setFingerprint(fp.data); setPush(pushSettings.data); setData(dataSources.data);
    setRules(ruleList.data); setIgnore(ignoreList.data); setEol(eolList.data);
    return [methods, src, creds, policy, probes, fp, pushSettings, dataSources, ruleList, ignoreList, eolList].every((r) => r.error === null);
  };
  const reload = async () => { await loadAll(); };
  useEffect(() => { void Promise.resolve().then(loadAll); }, []);

  // an AD scan runs: the AD card says so with its time; only the sources load again meanwhile, then everything once
  const reloadSources = async () => {
    const src = await load("/discovery/sources", (r: { sources: Source[] }) => r.sources);
    if (src.error === null) setSources(src.data);
  };
  usePollWhile(Boolean(sources?.some(scanActive)), reloadSources);
  useRunEnds(sources, (s) => s.id, scanActive, () => void reload());
  const scanningSource = sources?.filter(scanActive).sort((a, b) => Number(b.running) - Number(a.running))[0];

  // the sections of the former long page moved to pages of their own: old links (anchors) land there
  const router = useRouter();
  useEffect(() => {
    const target = MOVED_ANCHORS[window.location.hash];
    if (!target) return;
    const query = new URLSearchParams(window.location.search);
    if (target.endsWith("/rules") && query.get("ruleEvidence")) query.set("add", "1");
    const [path, hash] = target.split("#");
    router.replace(`${path}${query.size ? `?${query}` : ""}${hash ? `#${hash}` : ""}`);
  }, [router]);

  const all = status.data ?? [];
  const of = (pick: (m: string) => boolean) => all.filter((s) => pick(s.method));
  const short = (s: MethodStatus | undefined) => (s ? methodSummary(t, s).short : "");

  // Active Directory: sources on, the newest scan, a failed source in red, a skipped DC (another answered) in amber
  const ad = of((m) => m.startsWith("ad:") || m.startsWith("addc:"));
  const adFailed = failedProblem(t, ad);
  const failedSources = new Set(ad.filter((s) => s.method.startsWith("ad:") && !s.ok && s.lastError).map((s) => s.method.slice(3)));
  const skipped = ad.filter((s) => s.method.startsWith("addc:") && !s.ok && s.lastError && !failedSources.has(s.method.split(":")[1]));
  // a skipped DC links to its source on the AD page (the reason and the fix are there)
  const adProblem: Problem = adFailed ?? (skipped.length ? { tone: "warn", title: skipped.map((s) => s.lastError).join("\n"),
    text: t(countKey("discovered.status.dcSkippedLine", skipped.length), { n: skipped.length, reason: dcReasonShort(t, skipped[0].lastError) }).replace(/;$/, ""),
    href: adSourcesHref(skipped.map((s) => s.method.split(":")[1])) } : null);
  const sourcesOn = sources?.filter((s) => s.enabled).length;

  const neighbor = of((m) => m === "neighbor" || m === "neighbor_ptr");
  const probeRuns = of((m) => ["probe", "ptr", "ssh_banner", "fingerprint", "snmp"].includes(m));
  const reference = of((m) => m === "oui_sync" || m === "os_eol_sync");
  const dataList = data ? Object.entries(data) : [];
  const dataProblem: Problem = dataList.some(([, s]) => s.enabled && !s.envOff && s.lastError)
    ? { tone: "warn", text: o("syncFailed"), title: dataList.map(([, s]) => s.lastError).filter(Boolean).join("\n") } : null;

  return (
    <div className="space-y-6 p-6">
      <div>
        <BackToSettings />
        <PageHeader title={d("settingsTitle")} description={d("settingsDescription")}
          actions={<RefreshButton onRefresh={loadAll} label={d("refresh")} />} />
      </div>
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4" data-testid="discovery-overview">
        <MethodCard title={d("adTitle")} icon={FolderTree} href="/settings/discovery/ad" testId="discovery-card-ad"
          on={sources === null ? null : (sourcesOn ?? 0) > 0}
          onText={sources ? o(countKey("adOn", sources.length), { n: sourcesOn ?? 0, total: sources.length }) : undefined}
          lastRun={latest(ad.filter((s) => s.method.startsWith("ad:")))?.lastRunAt}
          result={short(latest(ad.filter((s) => s.method.startsWith("ad:"))))} problem={adProblem}
          running={scanningSource && <ScanRunning source={scanningSource} testId="discovery-card-ad-running" />} />
        <MethodCard title={d("passive")} icon={Network} href="/settings/discovery/neighbors" testId="discovery-card-neighbors"
          on={neighborGroups === null ? null : neighborGroups > 0}
          onText={neighborGroups ? o(countKey("neighborsOn", neighborGroups), { n: neighborGroups }) : undefined}
          lastRun={neighbor.find((s) => s.method === "neighbor")?.lastRunAt}
          result={short(neighbor.find((s) => s.method === "neighbor"))} problem={failedProblem(t, neighbor)} />
        <MethodCard title={d("active")} icon={Radar} href="/settings/discovery/probe" testId="discovery-card-probe"
          on={probe === null ? null : probe.enabled}
          onText={probe?.enabled && fingerprint ? (fingerprint.enabled ? o("probeFingerprintOn") : o("probeFingerprintOff")) : undefined}
          lastRun={probeRuns.find((s) => s.method === "probe")?.lastRunAt}
          result={short(probeRuns.find((s) => s.method === "probe"))} problem={failedProblem(t, probeRuns)} />
        <MethodCard title={d("clientPush")} icon={Send} href="/settings/discovery/push" testId="discovery-card-push"
          on={push} onText={sshAccounts !== null ? o(countKey("pushAccounts", sshAccounts), { n: sshAccounts }) : undefined}
          result={o("pushWhat")} />
        <MethodCard title={d("hostKeys.title")} icon={ShieldCheck} href={HOST_KEYS_HREF} testId="discovery-card-host-keys"
          result={hostKeys ? hostKeysCountsText(t, hostKeys) : undefined}
          problem={hostKeys ? stoppedJobLinks(hostKeys, (key, vars) => d(`hostKeys.${key}`, vars))
            .map(({ text, href }) => ({ tone: "warn" as const, text, href })) : undefined} />
        <MethodCard title={t("discovered.data.title")} icon={Database} href="/settings/discovery/reference" testId="discovery-card-reference"
          on={data === null ? null : dataList.some(([, s]) => s.enabled && !s.envOff)}
          lastRun={latest(reference)?.lastRunAt}
          result={dataList.map(([name, s]) => `${t(`discovered.data.${name}.short`)}: ${s.source === "synced" ? o("synced") : o("snapshot")}`).join(" - ")}
          problem={dataProblem} />
        <MethodCard title={d("rulesTitle")} icon={Tags} href="/settings/discovery/rules" testId="discovery-card-rules"
          result={rules ? d("rulesSummary", { admin: rules.rules.filter((r) => r.origin === "admin").length,
            shipped: rules.rules.filter((r) => r.origin === "shipped").length, off: rules.rules.filter((r) => !r.enabled).length }) : ""}>
          <ul className="space-y-0.5 text-sm" data-testid="discovery-rule-links">
            <li><Link className="underline-offset-2 hover:underline" href="/settings/discovery/ignore">{t("discovered.ignoreRules.title")}</Link>
              {ignore && <span className="text-muted-foreground" data-testid="discovery-ignore-summary">{" - "}
                {o(countKey("ignoreShort", ignore.rules.length), { rules: ignore.rules.length, byHand: ignore.ignoredByHand ?? 0 })}</span>}</li>
            <li><Link className="underline-offset-2 hover:underline" href="/settings/discovery/eol">{t("discovered.eol.overrides")}</Link>
              {eol && <span className="text-muted-foreground" data-testid="discovery-eol-summary">{" - "}{d(countKey("eolSummary", eol.overrides.length), { n: eol.overrides.length })}</span>}</li>
            <li><Link className="underline-offset-2 hover:underline" href="/settings/discovery/rules#discovery-misses">{d("misses.title")}</Link></li>
          </ul>
        </MethodCard>
      </div>

      <SettingsCard id="schedule" title={t("discovery.schedule.title")} icon={CalendarClock} testId="discovery-schedule-card"
        help={<>{t("discovery.schedule.help")}</>}>
        <ScheduleBlock sources={sources} probe={probe} neighborGroups={neighborGroups} canEdit={hasPermission("discovery:manage")} />
      </SettingsCard>

      <SettingsCard id="status" title={t("discovered.status.title")} testId="discovery-method-status"
        help={<>{o("statusHelp")}</>}>
        <More label={o("showStatus")}><MethodStatusBlock list={status} /></More>
      </SettingsCard>
    </div>
  );
}

/** One method on the overview: on/off, last run, a one-line result, at most one problem line, "Configure" */
function MethodCard({ title, icon: Icon, href, on, onText, lastRun, result, problem, running, children, testId }: {
  title: string; icon: LucideIcon; href: string; on?: boolean | null; onText?: string; lastRun?: string | null; result?: string;
  /** work of the method that runs now ("Scanning... 0:42") */
  running?: React.ReactNode;
  problem?: Problem | Problem[]; children?: React.ReactNode; testId: string;
}) {
  const { t } = useI18n();
  const o = (key: string, vars?: Record<string, string | number>) => t(`discovery.overview.${key}`, vars);
  return (
    <section className="flex flex-col gap-2 rounded-lg border bg-card p-4" data-testid={testId}>
      <div className="flex items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 text-sm font-semibold">
          <Icon className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />{title}</h2>
        {on !== undefined && <span className="shrink-0 text-xs" data-testid={`${testId}-state`}>
          {on === null ? <span className="text-muted-foreground">-</span>
            : on ? <StateText tone="good">{o("on")}</StateText> : <span className="text-muted-foreground">{o("off")}</span>}</span>}
      </div>
      {onText && <p className="truncate text-xs text-muted-foreground" title={onText}>{onText}</p>}
      {lastRun !== undefined && <p className="text-xs text-muted-foreground">
        {o("lastRun")}: {lastRun ? formatDateTime(lastRun) : o("never")}</p>}
      {running && <p className="text-sm">{running}</p>}
      {result && <p className="line-clamp-2 text-sm" title={result} data-testid={`${testId}-result`}>{result}</p>}
      {children}
      {/* a problem with a count links to what it counts (the jobs, the source with the skipped DC, the failed method) */}
      {(Array.isArray(problem) ? problem : [problem]).filter((p): p is NonNullable<Problem> => Boolean(p)).map((p) => (
        <p key={p.text} className="truncate text-sm" title={p.title ?? p.text} data-testid={`${testId}-problem`}
          role={p.tone === "bad" ? "alert" : undefined}>
          {p.href ? <Link href={p.href} className={`underline underline-offset-2 ${p.tone === "bad" ? "decoration-red-500/60" : "decoration-amber-500/60"}`}>
            <StateText tone={p.tone}>{p.text}</StateText></Link> : <StateText tone={p.tone}>{p.text}</StateText>}</p>))}
      <div className="mt-auto pt-1">
        <Button asChild size="sm" variant="outline"><Link href={href} data-testid={`${testId}-configure`}>{o("configure")}</Link></Button>
      </div>
    </section>
  );
}
