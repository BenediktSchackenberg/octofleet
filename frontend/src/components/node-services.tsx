"use client";

import { Fragment, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, ChevronRight, Cog, Copy, Download, Search } from "lucide-react";
import { ClearButton } from "@/components/ui/clear-button";
import { INLINE_ICON } from "@/components/ui/inline-icon";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useI18n } from "@/lib/i18n-context";
import { copyText } from "@/lib/clipboard";
import { fileNamePart, fileStamp, saveText, toCsv } from "@/lib/download";
import { DecodedPowerShell } from "@/components/decoded-powershell";

/** One service, whichever agent reported it. */
export interface NodeService {
  name: string;
  /** Windows: display name; Linux: the unit's description */
  displayName?: string;
  description?: string;
  state: "running" | "stopped" | "failed" | "other";
  /** state as the agent reported it (Windows: Running/Stopped/…; Linux: activeState/subState) */
  rawState: string;
  /** Windows: Auto/Manual/Disabled; Linux: enabled/disabled */
  startType?: string;
  /** Windows only: the account the service runs as */
  account?: string;
  /** Windows only: the command line (Win32_Service.PathName) */
  commandLine?: string;
  /** Windows only: the process it runs in, short - "svchost -k netsvcs" or "sqlservr.exe" */
  host?: string;
}

/**
 * The process a Windows service runs in, from its command line: a shared service host by its group
 * ("svchost -k LocalServiceNetworkRestricted" - the services of one group share one svchost.exe),
 * else the program's file name. Command lines come from the node: anything unusual (no .exe, odd
 * quotes, a driver path) gives the last path part, never an exception.
 */
export function serviceHost(commandLine: string | undefined): string | undefined {
  const line = commandLine?.trim();
  if (!line) return undefined;
  const svchost = /(?:^|[\\/"])svchost\.exe"?(?:\s.*?)?\s[-/]k\s+"?([^\s"]+)/i.exec(line);
  if (svchost) return `svchost -k ${svchost[1]}`;
  // the program: quoted up to the closing quote, else up to ".exe" (unquoted paths with spaces), else the first word
  const quoted = /^"([^"]+)"/.exec(line);
  const exe = /^(.*?\.exe)(?=\s|$)/i.exec(line);
  const program = quoted?.[1] ?? exe?.[1] ?? line.split(/\s+/)[0];
  const name = program.replace(/"/g, "").split(/[\\/]/).filter(Boolean).pop();
  return name || undefined;
}

type Raw = Record<string, unknown>;
const text = (value: unknown) => (typeof value === "string" && value.trim() ? value.trim() : undefined);

/**
 * A row of a Linux agent before 0.5.42 for a not-found or failed unit: systemctl put a marker (● or *)
 * in front of the unit, the agent took it as the name and every field moved one to the right -
 * {name: "●", loadState: "auditd.service", activeState: "not-found", subState: "inactive",
 * description: "dead auditd.service"}. Moved back here; rows of newer agents are returned as they are.
 */
function unshiftLinuxService(s: Raw): Raw {
  const unit = text(s.loadState);
  if (!unit?.endsWith(".service") || /[A-Za-z0-9]/.test(text(s.name) ?? "")) return s;
  const [sub = "", ...description] = (text(s.description) ?? "").split(" ");
  return {
    name: unit.slice(0, -".service".length),
    loadState: s.activeState,
    activeState: s.subState,
    subState: sub,
    description: description.join(" "),
  };
}

/**
 * The services of a node in one shape. Windows agent (SystemCollector, stored in system_current.services):
 * {total, running, services: [{name, displayName, state, startMode, startName, description}]}.
 * Linux agent (collect_services, stored in linux_data_current.services):
 * {services: [{name, loadState, activeState, subState, description}], enabledServices: [...]}.
 * Returns null when neither agent reported services (not collected), [] when it reported none.
 */
export function normalizeServices(windows: unknown, linux: unknown): NodeService[] | null {
  const linuxData = linux && typeof linux === "object" ? (linux as Raw) : null;
  if (linuxData && Array.isArray(linuxData.services)) {
    const enabled = new Set(Array.isArray(linuxData.enabledServices) ? (linuxData.enabledServices as string[]) : []);
    return (linuxData.services as Raw[]).map((raw) => {
      const s = unshiftLinuxService(raw);
      const active = text(s.activeState) ?? "";
      const sub = text(s.subState);
      const load = text(s.loadState);
      const name = text(s.name) ?? "?";
      return {
        name,
        description: text(s.description),
        state: active === "active" ? "running" : active === "failed" ? "failed" : active === "inactive" ? "stopped" : "other",
        // a unit systemd only knows from a reference (not-found) or could not load: say so
        rawState: (sub ? `${active} (${sub})` : active) + (load && load !== "loaded" ? `, ${load}` : ""),
        startType: enabled.size > 0 ? (enabled.has(name) ? "enabled" : "disabled") : undefined,
      };
    });
  }
  const windowsData = windows && typeof windows === "object" ? (windows as Raw) : null;
  const list = Array.isArray(windows) ? (windows as Raw[]) : windowsData && Array.isArray(windowsData.services) ? (windowsData.services as Raw[]) : null;
  // No list, or the bare empty list other agents leave in system_current.services: not collected
  if (!list || (Array.isArray(windows) && list.length === 0)) return null;
  return list.map((s) => {
    const state = text(s.state) ?? text(s.status) ?? "";
    const lower = state.toLowerCase();
    return {
      name: text(s.name) ?? "?",
      displayName: text(s.displayName),
      description: text(s.description),
      state: lower === "running" ? "running" : lower === "stopped" ? "stopped" : "other",
      rawState: state,
      startType: text(s.startMode) ?? text(s.startType),
      account: text(s.startName),
      commandLine: text(s.pathName),
      host: serviceHost(text(s.pathName)),
    };
  });
}

const STATE_FILTERS = ["all", "running", "stopped", "failed"] as const;

/** The services shown, as CSV: every field, also those the table only shows on expand */
export function servicesCsv(services: NodeService[]): string {
  return toCsv(
    ["Name", "Display name", "State", "State (reported)", "Start type", "Account", "Host", "Command line", "Description"], // i18n-ignore
    services.map((s) => [s.name, s.displayName, s.state, s.rawState, s.startType, s.account, s.host, s.commandLine, s.description]),
  );
}

export function NodeServices({ windows, linux, node }: { windows: unknown; linux: unknown; node?: string }) {
  const { t } = useI18n();
  const [query, setQuery] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  const [copied, setCopied] = useState<string | null>(null);
  const [exportFailed, setExportFailed] = useState(false);
  const [stateFilter, setStateFilter] = useState<(typeof STATE_FILTERS)[number]>("all");
  const services = useMemo(() => normalizeServices(windows, linux), [windows, linux]);

  if (services === null) {
    // Shown, not hidden: an empty tab could be mistaken for a node without services
    return (
      <Card>
        <CardHeader><CardTitle><Cog className={INLINE_ICON} aria-hidden="true" />{t("nodeServices.title")}</CardTitle></CardHeader>
        <CardContent><p className="text-muted-foreground">{t("nodeServices.notCollected")}</p></CardContent>
      </Card>
    );
  }

  const count = (state: NodeService["state"]) => services.filter((s) => s.state === state).length;
  const needle = query.trim().toLowerCase();
  const shown = services
    .filter((s) => stateFilter === "all" || s.state === stateFilter)
    .filter((s) => !needle || [s.name, s.displayName, s.description, s.commandLine].some((v) => v?.toLowerCase().includes(needle)))
    .sort((a, b) => (a.state === "failed" ? 0 : 1) - (b.state === "failed" ? 0 : 1) || a.name.localeCompare(b.name));
  const showAccount = services.some((s) => s.account);
  const showHost = services.some((s) => s.host);
  const columns = 4 + (showAccount ? 1 : 0) + (showHost ? 1 : 0);
  const toggle = (name: string) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  const copy = async (name: string, value: string) => {
    if (await copyText(value)) {
      setCopied(name);
      setTimeout(() => setCopied((c) => (c === name ? null : c)), 1500);
    }
  };
  // The rows shown (filter and search applied), made here: the page has them all already
  const exportView = () => {
    setExportFailed(!saveText(`services-${fileNamePart(node ?? "node")}-${fileStamp()}.csv`, servicesCsv(shown)));
  };
  const badge = (state: NodeService["state"]) =>
    state === "running" ? "default" : state === "failed" ? "destructive" : "secondary";

  return (
    <Card>
      <CardHeader>
        <CardTitle><Cog className={INLINE_ICON} aria-hidden="true" />{t("nodeServices.titleCount", { count: services.length })}</CardTitle>
        <CardDescription>
          {t("nodeServices.summary", { running: count("running"), stopped: count("stopped"), failed: count("failed") })}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap gap-2">
          <div className="relative flex-1 min-w-[200px]">
            <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
            <input
              ref={searchRef}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Escape" && query) { e.preventDefault(); setQuery(""); } }}
              placeholder={t("nodeServices.search")}
              aria-label={t("nodeServices.search")}
              data-testid="services-search"
              className="w-full pl-9 pr-9 py-2 bg-card border border-border rounded-lg text-sm"
            />
            {query && (
              <ClearButton label={t("nodeServices.clearSearch")} testId="services-search-clear"
                onClick={() => { setQuery(""); searchRef.current?.focus(); }} />
            )}
          </div>
          <select
            value={stateFilter}
            onChange={(e) => setStateFilter(e.target.value as (typeof STATE_FILTERS)[number])}
            className="px-3 py-2 bg-card border border-border rounded-lg text-sm"
          >
            {STATE_FILTERS.map((f) => (
              <option key={f} value={f}>{t(`nodeServices.filter.${f}`)}</option>
            ))}
          </select>
          <button type="button" onClick={exportView} disabled={shown.length === 0} title={t("nodeServices.exportHelp")}
            data-testid="services-export"
            className="flex items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-sm text-muted-foreground hover:text-foreground disabled:opacity-50">
            <Download className="h-4 w-4" aria-hidden="true" />{t("nodeServices.export")}
          </button>
        </div>
        {exportFailed && <p className="text-sm text-destructive">{t("nodeServices.exportFailed")}</p>}
        {shown.length === 0 ? (
          <p className="text-muted-foreground text-sm">{services.length === 0 ? t("nodeServices.none") : t("nodeServices.noMatch")}</p>
        ) : (
          <div className="max-h-[600px] overflow-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-8"><span className="sr-only">{t("nodeServices.details")}</span></TableHead>
                  <TableHead>{t("nodeServices.col.name")}</TableHead>
                  <TableHead>{t("nodeServices.col.state")}</TableHead>
                  <TableHead>{t("nodeServices.col.startType")}</TableHead>
                  {showAccount && <TableHead>{t("nodeServices.col.account")}</TableHead>}
                  {showHost && <TableHead>{t("nodeServices.col.host")}</TableHead>}
                </TableRow>
              </TableHeader>
              <TableBody>
                {shown.map((s) => {
                  const expanded = open.has(s.name);
                  return (
                  <Fragment key={s.name}>
                  <TableRow className="cursor-pointer" onClick={() => toggle(s.name)}>
                    <TableCell className="w-8 pr-0">
                      <button type="button" aria-expanded={expanded} aria-label={t("nodeServices.details")}
                        data-testid="service-expand"
                        onClick={(e) => { e.stopPropagation(); toggle(s.name); }}
                        className="text-muted-foreground hover:text-foreground">
                        {expanded ? <ChevronDown className="h-4 w-4" aria-hidden="true" /> : <ChevronRight className="h-4 w-4" aria-hidden="true" />}
                      </button>
                    </TableCell>
                    <TableCell>
                      <div className="font-mono text-sm">{s.name}</div>
                      {(s.displayName || s.description) && (
                        <div className="text-xs text-muted-foreground truncate max-w-[480px]" title={s.description ?? s.displayName}>
                          {s.displayName && s.displayName !== s.name ? s.displayName : s.description}
                        </div>
                      )}
                    </TableCell>
                    <TableCell>
                      <Badge variant={badge(s.state)} title={s.rawState}>
                        {t(`nodeServices.state.${s.state}`)}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-sm">{s.startType ?? "-"}</TableCell>
                    {showAccount && <TableCell className="text-sm text-muted-foreground">{s.account ?? "-"}</TableCell>}
                    {showHost && (
                      <TableCell className="font-mono text-xs text-muted-foreground truncate max-w-[280px]" title={s.commandLine}>
                        {s.host ?? "-"}
                      </TableCell>
                    )}
                  </TableRow>
                  {expanded && (
                    <TableRow className="hover:bg-transparent" data-testid="service-details">
                      <TableCell />
                      <TableCell colSpan={columns - 1} className="space-y-2 py-3 text-sm whitespace-normal">
                        {s.commandLine && (
                          <div className="grid grid-cols-[10rem_1fr_auto] items-start gap-x-3">
                            <span className="text-muted-foreground">{t("nodeServices.commandLine")}</span>
                            <span className="min-w-0">
                              <code className="font-mono text-xs break-all">{s.commandLine}</code>
                              <DecodedPowerShell command={s.commandLine} className="mt-2" />
                            </span>
                            <button type="button" onClick={() => copy(s.name, s.commandLine ?? "")} title={t("nodeDetail.copy.copy")}
                              className="text-muted-foreground hover:text-foreground">
                              {copied === s.name ? <Check className="h-4 w-4" aria-hidden="true" /> : <Copy className="h-4 w-4" aria-hidden="true" />}
                              <span className="sr-only">{copied === s.name ? t("nodeDetail.copy.copied") : t("nodeDetail.copy.copy")}</span>
                            </button>
                          </div>
                        )}
                        <div className="grid grid-cols-[10rem_1fr_auto] items-start gap-x-3">
                          <span className="text-muted-foreground">{t("nodeServices.description")}</span>
                          <span className="break-words">{s.description ?? "-"}</span>
                        </div>
                        {s.rawState && (
                          <div className="grid grid-cols-[10rem_1fr_auto] items-start gap-x-3">
                            <span className="text-muted-foreground">{t("nodeServices.reportedState")}</span>
                            <span className="font-mono text-xs">{s.rawState}</span>
                          </div>
                        )}
                      </TableCell>
                    </TableRow>
                  )}
                  </Fragment>
                  );
                })}
              </TableBody>
            </Table>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
