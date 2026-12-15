/**
 * A node's uptime, counted on in the browser from its boot time - not the text the agent sent with
 * its last full inventory, which stayed at that value until the next one ("1m" for hours).
 *
 * Linux agents send `lastBootTime` in UTC without offset, Windows agents the node's local time
 * without offset (both as of the last inventory). The Windows offset follows from the same report:
 * the server's `reportedAt` minus the agent's `uptimeHours` is the boot in UTC (to about a minute;
 * a report that waited a few minutes in a queue does not matter), its distance to the local boot
 * time is the node's UTC offset, rounded to 15 minutes. The exact boot is then the local time minus
 * that offset.
 */

export interface BootReport {
  lastBootTime?: string | null;
  uptimeHours?: number | null;
  /** When the server stored the report, with offset */
  reportedAt?: string | null;
}

const MINUTE = 60_000;
const QUARTER = 15 * MINUTE;
/** UTC offsets reach from -12:00 to +14:00 */
const MAX_OFFSET = 14 * 60 * MINUTE;
const HAS_OFFSET = /(Z|[+-]\d\d:?\d\d)$/i;

function parse(value: string): number | null {
  const ms = Date.parse(value);
  return Number.isNaN(ms) ? null : ms;
}

/** The node's boot as epoch milliseconds, or null when the report does not tell it. */
export function bootInstant(report: BootReport | null | undefined, linux: boolean): number | null {
  if (!report) return null;
  const { lastBootTime, uptimeHours, reportedAt } = report;
  const reported = reportedAt ? parse(reportedAt) : null;
  const fromUptime = reported !== null && typeof uptimeHours === "number" && Number.isFinite(uptimeHours)
    ? reported - uptimeHours * 60 * MINUTE : null;
  if (!lastBootTime) return fromUptime;
  if (HAS_OFFSET.test(lastBootTime)) return parse(lastBootTime);
  const asUtc = parse(`${lastBootTime}Z`);
  if (asUtc === null) return fromUptime;
  if (linux) return asUtc;
  // Windows: local time without offset
  if (fromUptime === null) return null;
  const offset = Math.round((asUtc - fromUptime) / QUARTER) * QUARTER;
  return Math.abs(offset) <= MAX_OFFSET ? asUtc - offset : fromUptime;
}

export interface UptimeParts { days: number; hours: number; minutes: number }

/** Whole days, hours and minutes from boot to `end` (0 when the clocks disagree). */
export function uptimeParts(boot: number, end: number): UptimeParts {
  const minutes = Math.max(0, Math.floor((end - boot) / MINUTE));
  return { days: Math.floor(minutes / 1440), hours: Math.floor((minutes % 1440) / 60), minutes: minutes % 60 };
}

type Translate = (key: string, params?: Record<string, string | number>) => string;

/** "10d 4h 33m" / "10 T. 4 Std. 33 Min." / "10 d 4 h 33 min" - the larger units only when not 0. */
export function formatUptime(parts: UptimeParts, t: Translate): string {
  if (parts.days > 0) return t("nodeDetail.uptime.days", { ...parts });
  if (parts.hours > 0) return t("nodeDetail.uptime.hours", { ...parts });
  return t("nodeDetail.uptime.minutes", { ...parts });
}
