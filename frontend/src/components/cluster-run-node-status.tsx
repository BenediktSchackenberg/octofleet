"use client";

import Link from "next/link";
import { CalendarClock, CheckCircle2, CircleDashed, CircleMinus, CirclePause, CircleStop, CircleX, Clock, Hand, LoaderCircle, PackageCheck,
  SkipForward, type LucideIcon } from "lucide-react";
import { StateText } from "@/components/ui/facts";
import type { RunNodeStatus } from "@/lib/cluster-runs";
import { nodeStatusParts } from "@/lib/run-node-status";
import type { RunTextLocale } from "@/lib/run-text";

type T = (k: string, p?: Record<string, string | number>) => string;

const LOOK: Record<RunNodeStatus["code"], { icon: LucideIcon; tone?: "good" | "bad" | "warn"; muted?: boolean }> = {
  waiting: { icon: Clock, muted: true },
  working: { icon: LoaderCircle },
  waiting_for_you: { icon: Hand, tone: "warn" },
  on_hold: { icon: CirclePause, tone: "bad" },
  window: { icon: CalendarClock, tone: "warn" },
  staged: { icon: PackageCheck, tone: "warn" },
  done: { icon: CheckCircle2, tone: "good" },
  nothing_to_do: { icon: CircleMinus, muted: true },
  failed: { icon: CircleX, tone: "bad" },
  stopped: { icon: CircleStop, tone: "warn" },
  skipped: { icon: SkipForward, tone: "warn" },
  not_reached: { icon: CircleDashed, muted: true },
};
const WITH_DETAILS = ["failed", "stopped", "skipped"];

/** A node's status in a cluster run: icon and words, then its facts; a failed one with its reason and the link to its steps */
export function NodeRunStatus({ t, lang, status, detailsHref }: { t: T; lang: RunTextLocale; status: RunNodeStatus; detailsHref: string }) {
  const { icon: Icon, tone, muted } = LOOK[status.code];
  const { head, facts, reason } = nodeStatusParts(t, lang, status);
  return (
    <div className="min-w-48 max-w-xl space-y-0.5 whitespace-normal" data-testid="node-run-status" data-status={status.code}>
      <div className={muted ? "text-muted-foreground" : undefined}>
        <StateText tone={tone}>
          <span className="flex items-start gap-1.5">
            <Icon className={`mt-0.5 size-4 shrink-0 ${status.code === "working" ? "animate-spin motion-reduce:animate-none" : ""}`} aria-hidden="true" />
            {head}
          </span>
        </StateText>
      </div>
      {facts.length > 0 && <div className="pl-5.5 text-xs text-muted-foreground" title={status.updates?.join("\n") || undefined}>{facts.join(" · ")}</div>}
      {reason && <div className="line-clamp-4 pl-5.5 text-xs wrap-anywhere" title={reason}>{reason}</div>}
      {WITH_DETAILS.includes(status.code) && (
        <Link href={detailsHref} className="inline-block pl-5.5 text-xs text-primary hover:underline" data-testid="node-run-details">
          {t("clusterRuns.nodeStatus.details")}
        </Link>
      )}
    </div>
  );
}
