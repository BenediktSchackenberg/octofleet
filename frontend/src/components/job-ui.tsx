"use client";

import { Ban, CheckCircle2, Clock, FolderTree, Globe, LoaderCircle, Monitor, Tag, XCircle } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";

/** Shared parts of the Jobs list and the job page: states as coloured text with an icon, readable job
 *  types, the target with its kind's icon, durations (docs/UI-STYLE.md: colour carries state). */

export type JobState = "running" | "queued" | "pending" | "success" | "failed" | "cancelled" | "restarting";

const STATE_LOOK: Record<JobState, { icon: LucideIcon; color: string; spin?: boolean }> = {
  running: { icon: LoaderCircle, color: "text-blue-500", spin: true },
  queued: { icon: Clock, color: "text-blue-500" },
  pending: { icon: Clock, color: "text-amber-500" },
  success: { icon: CheckCircle2, color: "text-green-500" },
  failed: { icon: XCircle, color: "text-red-500" },
  cancelled: { icon: Ban, color: "text-muted-foreground" },
  // a cluster run's check answered while its node still restarted: the run reads it again
  restarting: { icon: Clock, color: "text-amber-500" },
};

/** A job's or a run's state: icon and word in the state's colour */
export function JobStateText({ state, className = "" }: { state: string; className?: string }) {
  const { t } = useI18n();
  const look = STATE_LOOK[state as JobState] ?? STATE_LOOK.pending;
  const Icon = look.icon;
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap ${look.color} ${className}`}>
      <Icon className={`size-3.5 shrink-0 ${look.spin ? "animate-spin" : ""}`} aria-hidden="true" />
      {t(`jobsPage.status.${state}`)}
    </span>
  );
}

/** The job type in words ("Search for updates"), the raw type for one without a text */
export function useJobTypeLabel() {
  const { t } = useI18n();
  return (type: string | null | undefined) => {
    if (!type) return "";
    const key = `jobsPage.types.${type}`;
    const label = t(key);
    return label === key ? type : label;
  };
}

const TARGET_ICONS: Record<string, LucideIcon> = { all: Globe, device: Monitor, group: FolderTree, tag: Tag };

/** Whom a job is for: all nodes, a node, a group or a tag, with its icon */
export function JobTarget({ type, name }: { type: string; name?: string | null }) {
  const { t } = useI18n();
  const Icon = TARGET_ICONS[type] ?? Monitor;
  const label = type === "all" ? t("jobsPage.create.targetAll") : name && name !== "-" ? name : type;
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5">
      <Icon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
      <span className="truncate">{label}</span>
    </span>
  );
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "";
  if (ms < 1000) return `${ms} ms`;
  if (ms < 60000) return `${(ms / 1000).toFixed(1)} s`;
  return `${Math.floor(ms / 60000)} min ${Math.floor((ms % 60000) / 1000)} s`;
}

/** The first line of an error, for a table cell (the whole text goes in its tooltip) */
export function firstLine(text: string | null | undefined): string {
  return (text || "").trim().split("\n").find((line) => line.trim()) ?? "";
}
