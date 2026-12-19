"use client";

import Link from "next/link";
import { Hourglass } from "lucide-react";
import { useJobTypeLabel } from "@/components/job-ui";
import { formatDateTimeMinutes } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";

const tone = "text-amber-700 dark:text-amber-400";

/** The agents run one job at a time (backend job_queue): a run that has not started while another job runs on its node
 *  carries `waits_behind`, that job - read by the server when the run is shown, gone as soon as it runs. */
export interface WaitsBehind {
  instance_id: string;
  job_id: string;
  job_name: string | null;
  command_type: string | null;
  started_at: string | null;
}

/** "Waits behind Install updates "2026-12 updates" on NODE1, running since 19.12.2026 21:20 - the agent runs one job
 *  at a time - Open that job". `compact`: one truncated line for a table cell (the text is the title), without the link. */
export function WaitsBehindLine({ behind, node, compact = false }: {
  behind: WaitsBehind; node: string | null; compact?: boolean;
}) {
  const { t } = useI18n();
  const typeLabel = useJobTypeLabel();
  const values = {
    type: typeLabel(behind.command_type) || "-",
    name: behind.job_name || behind.job_id.slice(0, 8),
    node: node || "-",
    since: formatDateTimeMinutes(behind.started_at),
  };
  const text = t(behind.started_at ? "jobQueue.behind" : "jobQueue.behindNoTime", values);
  const common = { role: "status", title: `${text} - ${t("jobQueue.hint")}`, "data-testid": "job-waits-behind",
    "data-behind": behind.job_id } as const;
  if (compact) {
    return (
      <span className={`flex min-w-0 max-w-full items-center gap-x-1 text-xs ${tone}`} {...common}>
        <Hourglass className="size-3.5 shrink-0" aria-hidden="true" />
        <span className="min-w-0 truncate">{text}</span>
      </span>
    );
  }
  // inline (not flex): a long line wraps as text, the icon stays at its start
  return (
    <span className={`text-xs ${tone}`} {...common}>
      <Hourglass className="mr-1 inline size-3.5 align-[-3px]" aria-hidden="true" />
      {text} - <Link href={`/jobs/${behind.job_id}`} className="font-medium underline underline-offset-2"
        onClick={(e) => e.stopPropagation()}>{t("jobQueue.open")}</Link>
    </span>
  );
}
