"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { toast } from "sonner";

export type JobToastKind = "success" | "info" | "warning" | "error";

/** The node and job a popup reports on */
export interface JobToastTarget {
  nodeUuid?: string;
  /** Shown in the title; without it the title is the message alone */
  nodeName?: string;
  /** The node page's tab the node link opens (e.g. "updates") */
  tab?: string;
  jobId?: string;
}

/** How long a job's result stays when it went well: long enough to read a few lines. A result that
 *  needs attention (warning, error) stays until it is closed. */
export const JOB_TOAST_MS = 20_000;

type T = (key: string, params?: Record<string, string | number>) => string;

/**
 * The popup of a finished node job. A popup can outlive the page it was started on (the user opens
 * another node meanwhile), so it names its node in the title and links to the node and the job -
 * the job page keeps the full result after the popup is gone.
 */
export function jobToast(t: T, kind: JobToastKind, text: string, target: JobToastTarget,
  options: { description?: ReactNode; duration?: number } = {}) {
  const { nodeUuid, nodeName, tab, jobId } = target;
  const title = nodeName ? t("jobToast.title", { node: nodeName, text }) : text;
  const links = (nodeUuid || jobId) ? (
    <span className="flex flex-wrap gap-x-3 text-xs">
      {nodeUuid && (
        <Link className="underline underline-offset-2" href={`/nodes/${nodeUuid}${tab ? `?tab=${tab}` : ""}`}>
          {t("jobToast.openNode")}
        </Link>
      )}
      {jobId && (
        <Link className="underline underline-offset-2" href={`/jobs/${jobId}`}>{t("jobToast.openJob")}</Link>
      )}
    </span>
  ) : null;
  const description = options.description || links ? (
    <div className="space-y-1.5">
      {options.description ? <div className="whitespace-pre-line">{options.description}</div> : null}
      {links}
    </div>
  ) : undefined;
  const duration = options.duration ?? (kind === "warning" || kind === "error" ? Infinity : JOB_TOAST_MS);
  toast[kind](title, { description, duration });
}
