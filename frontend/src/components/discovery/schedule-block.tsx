"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTimeMinutes, formatTime } from "@/lib/format";
import { countKey } from "@/lib/plural";
import { StateText } from "@/components/ui/facts";
import { SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { type Source } from "./sources-block";
import { type ProbeSettings } from "./probe-settings-block";
import { load } from "./loaded";

/** A subnet's recurring probe (GET /discovery/probe-schedules) */
export type ProbeSchedule = {
  id: string; cidr: string; every: "daily" | "weekly"; weekday: number | null; nextRunAt: string | null;
  lastQueuedAt: string | null; lastSkippedAt: string | null; lastJob: { id: string; status: string; found: number } | null;
};
type Every = "off" | "daily" | "weekly";

/** The neighbor report intervals offered (the server takes 15 minutes to 24 hours) */
const REPORT_CHOICES = [15, 30, 60, 120, 240, 480, 720, 1440];
const DAYS = [1, 2, 3, 4, 5, 6, 7];

/**
 * A select that saves on commit - a click on an option, Enter, leaving it, or a pause of COMMIT_PAUSE_MS after the
 * last key - not on every change: the arrow keys change a closed select's value step by step, and each step was
 * saved and audited (R6-6). While a save runs (onCommit's promise) the committed choice stays shown: falling back to
 * the old value until the answer came, the next arrow key stepped from the old value.
 */
const COMMIT_PAUSE_MS = 1500;
function CommitSelect({ value, onCommit, children, ...rest }: Omit<React.SelectHTMLAttributes<HTMLSelectElement>, "value" | "onChange"> & {
  value: string | number; onCommit: (value: string) => void | Promise<void>; "data-testid"?: string;
}) {
  const [pending, setPending] = useState<string | null>(null);
  const keyboard = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  const saving = useRef<string | null>(null);
  const commit = (next: string) => {
    if (timer.current) { clearTimeout(timer.current); timer.current = null; }
    if (next === String(value)) { setPending(null); return; }
    saving.current = next;
    // shown until the save is done (then the value is the saved one, or the old one after an error) - unless a
    // newer choice was made meanwhile
    void Promise.resolve(onCommit(next)).finally(() => {
      if (saving.current !== next) return;
      saving.current = null;
      setPending((shown) => (shown === next ? null : shown));
    });
  };
  return (
    <select {...rest} value={pending ?? value}
      onPointerDown={() => { keyboard.current = false; }}
      onKeyDown={(e) => {
        if (e.key === "Enter") { if (pending !== null && timer.current) { e.preventDefault(); commit(pending); } return; }
        keyboard.current = true;
      }}
      onChange={(e) => {
        const next = e.target.value;
        if (!keyboard.current) { setPending(next); commit(next); return; }
        setPending(next);
        if (timer.current) clearTimeout(timer.current);
        timer.current = setTimeout(() => commit(next), COMMIT_PAUSE_MS);
      }}
      onBlur={() => { keyboard.current = false; if (pending !== null && timer.current) commit(pending); }}>
      {children}
    </select>
  );
}

/** The browser's time zone (the zone the page shows times in) */
function browserTimeZone(): string {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"; } catch { return "UTC"; }
}

/** The next scheduled AD scan: the last one plus the source's interval; never scanned: at once */
export function nextAdScan(source: Source, now: number): Date | null {
  if (!source.enabled) return null;
  if (!source.last_run_at) return new Date(now);
  return new Date(new Date(source.last_run_at).getTime() + (source.schedule_minutes ?? 60) * 60_000);
}

/**
 * Settings -> Discovery -> Discovery schedule: when each method runs, in one place - the AD sources (their scan
 * interval, set on the AD page), how often agents report their neighbor table (a server setting the agents get with
 * their policy) and a recurring probe per subnet (daily or weekly, queued when the probe window opens). Each line
 * says its next run. Modelled on the discovery schedules per method of ConfigMgr and the scan schedules per target
 * of Lansweeper.
 */
export function ScheduleBlock({ sources, probe, neighborGroups, canEdit }: {
  sources: Source[] | null; probe: ProbeSettings | null; neighborGroups: number | null; canEdit: boolean;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.schedule.${key}`, vars);
  const [reportMinutes, setReportMinutes] = useState<number | null>(null);
  const [schedules, setSchedules] = useState<ProbeSchedule[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [cidr, setCidr] = useState("");
  const [every, setEvery] = useState<Every>("daily");
  const [weekday, setWeekday] = useState(1);
  const [now] = useState(() => Date.now());  // the page's time: "due now" or the next run's time

  useEffect(() => {
    void Promise.all([
      load("/discovery/neighbor-settings", (r: { reportMinutes?: number }) => r?.reportMinutes ?? 60),
      load("/discovery/probe-schedules", (r: { schedules?: ProbeSchedule[] }) => r?.schedules ?? []),
    ]).then(([neighbors, probes]) => {
      setReportMinutes(neighbors.data); setSchedules(probes.data); setError(neighbors.error ?? probes.error);
    });
  }, []);

  // an interval in a phrase, with the phrase's own one-form: "every hour" / "stündlich" / "cada hora", not
  // "every 1 hour" (countKey: the `...One` key for exactly one, as every count in these pages)
  const phrase = (key: "every" | "within" | "reportSaved", minutes: number) => (minutes % 60 === 0
    ? d(countKey(`${key}Hours`, minutes / 60), { n: minutes / 60 }) : d(`${key}Minutes`, { n: minutes }));

  const saveReport = async (minutes: number) => {
    const result = await apiClient.request<{ reportMinutes: number }>("/discovery/neighbor-settings", {
      method: "PUT", showErrorToast: false, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reportMinutes: minutes }),
    });
    if (!result.ok || !result.data) { setError(result.error); return; }
    setReportMinutes(result.data.reportMinutes); setError(null); setSaved(phrase("reportSaved", result.data.reportMinutes));
  };
  const saveProbe = async (subnet: string, value: Every, day: number | null) => {
    const result = await apiClient.request<{ schedules: ProbeSchedule[] }>("/discovery/probe-schedules", {
      method: "PUT", showErrorToast: false, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cidr: subnet, every: value, weekday: value === "weekly" ? day : null }),
    });
    if (!result.ok || !result.data) { setError(result.error); return false; }
    setSchedules(result.data.schedules); setError(null); setSaved(d("probeSaved", { cidr: subnet }));
    return true;
  };

  const window = probe?.window;
  // without a window the server queues at 00:00 UTC: said in the user's own time and zone, like every other time
  const midnightUtc = new Date(now);
  midnightUtc.setUTCHours(0, 0, 0, 0);
  const windowText = window
    ? d("windowOpens", { start: window.start, timezone: window.timezone, days: window.days.map((day) => t(`discovery.probe.day${day}`)).join(", ") })
    : d("noWindow", { time: formatTime(midnightUtc, { hour: "numeric", minute: "2-digit" }), timezone: browserTimeZone() });
  const everyText = (s: ProbeSchedule) => (s.every === "daily" ? d("daily") : d("weeklyOn", { day: t(`discovery.probe.day${s.weekday}`) }));
  const everySelect = (value: Every, onChange: (v: Every) => void | Promise<unknown>, label: string, testId: string) => (
    <CommitSelect className={SELECT_FIELD} aria-label={label} value={value} disabled={!canEdit} data-testid={testId}
      onCommit={async (v) => { await onChange(v as Every); }}>
      {(["off", "daily", "weekly"] as const).map((v) => <option key={v} value={v}>{d(v)}</option>)}
    </CommitSelect>
  );
  const daySelect = (value: number, onChange: (v: number) => void | Promise<unknown>, label: string, testId: string) => (
    <CommitSelect className={SELECT_FIELD} aria-label={label} value={value} disabled={!canEdit} data-testid={testId}
      onCommit={async (v) => { await onChange(Number(v)); }}>
      {DAYS.map((day) => <option key={day} value={day} disabled={!!window && !window.days.includes(day)}>{t(`discovery.probe.day${day}`)}</option>)}
    </CommitSelect>
  );

  return (
    <div className="space-y-3 text-sm" data-testid="discovery-schedule">
      <Table>
        <TableHeader><TableRow>
          <TableHead>{d("method")}</TableHead><TableHead>{d("when")}</TableHead><TableHead>{d("nextRun")}</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          {/* Active Directory: one line per source, the interval is set on the AD page */}
          {(sources ?? []).map((source) => {
            const next = nextAdScan(source, now);
            return (
              <TableRow key={source.id} data-testid={`discovery-schedule-ad-${source.id}`}>
                <TableCell><Link className="underline-offset-2 hover:underline" href={`/settings/discovery/ad?source=${encodeURIComponent(source.id)}`}>
                  {d("adSource", { name: source.name })}</Link></TableCell>
                <TableCell>{source.enabled ? phrase("every", source.schedule_minutes ?? 60) : d("off")}</TableCell>
                <TableCell data-testid="discovery-schedule-next">{source.running ? d("runningNow")
                  : next === null ? "-" : next.getTime() <= now ? d("dueNow") : formatDateTimeMinutes(next)}</TableCell>
              </TableRow>);
          })}
          {/* neighbor reports: one interval for every agent of the groups that report */}
          <TableRow data-testid="discovery-schedule-neighbors">
            <TableCell><Link className="underline-offset-2 hover:underline" href="/settings/discovery/neighbors">{d("neighbors")}</Link></TableCell>
            <TableCell>
              {reportMinutes === null ? "-" : canEdit
                ? <CommitSelect className={SELECT_FIELD} aria-label={d("reportInterval")} value={reportMinutes} data-testid="discovery-schedule-report"
                    onCommit={(v) => saveReport(Number(v))}>
                    {[...new Set([...REPORT_CHOICES, reportMinutes])].sort((a, b) => a - b).map((m) =>
                      <option key={m} value={m}>{phrase("every", m)}</option>)}
                  </CommitSelect>
                : phrase("every", reportMinutes)}
            </TableCell>
            <TableCell>{neighborGroups === null || reportMinutes === null ? "-" : neighborGroups > 0
              ? phrase("within", reportMinutes) : d("neighborsNone")}</TableCell>
          </TableRow>
          {/* recurring probes: one line per subnet */}
          {(schedules ?? []).map((s) => (
            <TableRow key={s.id} data-testid={`discovery-schedule-probe-${s.cidr}`}>
              <TableCell><Link className="underline-offset-2 hover:underline" href="/settings/discovery/probe">{d("probe", { cidr: s.cidr })}</Link></TableCell>
              <TableCell>
                {canEdit ? <div className="flex flex-wrap gap-2">
                  {everySelect(s.every, (v) => saveProbe(s.cidr, v, s.weekday ?? window?.days[0] ?? 1), d("everyFor", { cidr: s.cidr }),
                    `discovery-schedule-every-${s.cidr}`)}
                  {s.every === "weekly" && daySelect(s.weekday ?? 1, (v) => saveProbe(s.cidr, "weekly", v), d("dayFor", { cidr: s.cidr }),
                    `discovery-schedule-day-${s.cidr}`)}
                </div> : everyText(s)}
              </TableCell>
              <TableCell data-testid="discovery-schedule-next">
                {!probe?.enabled ? d("probingOff") : s.nextRunAt ? formatDateTimeMinutes(s.nextRunAt) : d("noDay")}
                {s.lastSkippedAt && (!s.lastQueuedAt || s.lastSkippedAt > s.lastQueuedAt) && <div className="text-xs">
                  <StateText tone="warn">{d("skipped", { time: formatDateTimeMinutes(s.lastSkippedAt) })}</StateText></div>}
                {s.lastJob && <div className="text-xs text-muted-foreground">{d("lastRun", { status: t(`discovery.probe.state.${s.lastJob.status}`) })}</div>}
              </TableCell>
            </TableRow>))}
        </TableBody>
      </Table>
      <p className="text-muted-foreground" data-testid="discovery-schedule-window">{windowText}</p>
      {canEdit && <form className="flex flex-wrap items-end gap-2" data-testid="discovery-schedule-add"
        onSubmit={(e) => { e.preventDefault(); void saveProbe(cidr.trim(), every, weekday).then((ok) => { if (ok) setCidr(""); }); }}>
        <Input className="h-9 w-44 font-mono" aria-label={d("subnet")} placeholder="10.0.0.0/24" value={cidr}
          onChange={(e) => setCidr(e.target.value)} />
        {everySelect(every, setEvery, d("everyNew"), "discovery-schedule-add-every")}
        {every === "weekly" && daySelect(weekday, setWeekday, d("dayNew"), "discovery-schedule-add-day")}
        <Button size="sm" type="submit" disabled={!cidr.trim() || every === "off"}>{d("addProbe")}</Button>
      </form>}
      {saved && !error && <p role="status"><StateText tone="good">{saved}</StateText></p>}
      {error && <p role="alert"><StateText tone="bad">{error}</StateText></p>}
    </div>
  );
}
