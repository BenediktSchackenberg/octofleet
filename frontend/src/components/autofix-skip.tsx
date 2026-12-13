"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { AlertTriangle } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";

/** What GET /remediation/jobs says about a skipped Auto-Fix job (winget had nothing to install) */
export interface AutoFixSkip {
  id: number;
  software_name: string;
  software_version: string;
  status: string;
  /** no_newer: winget's catalog has nothing above the installed version; not_applicable: its newer one does not apply */
  skip_reason?: string | null;
  /** winget's catalog version (agents that append `winget show`), else null */
  catalog_version?: string | null;
  /** the version the job's CVEs need (their highest fixed version) */
  needed_version?: string | null;
  /** skipped jobs of the same node and installed version */
  skip_count?: number | null;
  /** skipped often enough: winget's catalog is behind the version the CVEs need */
  fix_source_behind?: boolean;
}

/** "winget offers nothing newer than 158.0.8127.108; the CVEs need 159.0.8154.58", and "Fix source behind" once it
 *  was skipped often enough. Nothing for a job that was not skipped or has no reason (skipped before it was stored). */
export function AutoFixSkipLine({ job }: { job: AutoFixSkip }) {
  const { t } = useI18n();
  if (job.status !== "skipped" || !job.skip_reason) return null;
  const offer = job.skip_reason === "not_applicable"
    ? t("autoFixSkip.notApplicable")
    : job.catalog_version
      ? t("autoFixSkip.noNewer", { version: job.catalog_version })
      : t("autoFixSkip.noNewerInstalled", { version: job.software_version });
  const text = job.needed_version ? `${offer}; ${t("autoFixSkip.needs", { version: job.needed_version })}` : offer;
  return (
    <span className="block whitespace-normal text-xs text-muted-foreground" data-testid="autofix-skip">
      {text}
      {job.fix_source_behind && (
        <span className="mt-0.5 flex items-start gap-1 font-medium text-amber-700 dark:text-amber-400" title={t("autoFixSkip.behindHint")}
          data-testid="autofix-fix-source-behind">
          <AlertTriangle className="mt-px size-3.5 shrink-0" aria-hidden="true" />
          {t("autoFixSkip.behind", { count: job.skip_count ?? 0 })}
        </span>
      )}
    </span>
  );
}

/**
 * The node page's Vulnerabilities tab: the node's Auto-Fix updates winget skipped, newest per application, with why
 * (one request: GET /remediation/jobs?node_id=&status=skipped). Nothing without skipped jobs or without jobs:read.
 */
export function NodeAutoFixSkips({ nodeId }: { nodeId: string }) {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const allowed = hasPermission("jobs:read");
  const [jobs, setJobs] = useState<AutoFixSkip[]>([]);
  useEffect(() => {
    if (!allowed) return;
    let live = true;
    apiClient.get<{ jobs: AutoFixSkip[] }>(`/remediation/jobs?node_id=${encodeURIComponent(nodeId)}&status=skipped&limit=50`,
      { showErrorToast: false })
      .then((r) => { if (live) setJobs(r?.jobs ?? []); })
      .catch(() => { /* the tab works without it */ });
    return () => { live = false; };
  }, [nodeId, allowed]);
  // newest first from the server: keep the first per application and version
  const seen = new Set<string>();
  const latest = jobs.filter((j) => j.skip_reason && !seen.has(`${j.software_name}\u0000${j.software_version}`)
    && !!seen.add(`${j.software_name}\u0000${j.software_version}`));
  if (!latest.length) return null;
  return (
    <div className="rounded-md border px-4 py-3 text-sm" data-testid="node-autofix-skips">
      <div className="mb-1 font-medium">{t("autoFixSkip.nodeTitle")}</div>
      <ul className="space-y-1.5">
        {latest.map((job) => (
          <li key={job.id}>
            <span>{job.software_name} {job.software_version}</span>
            <AutoFixSkipLine job={job} />
          </li>
        ))}
      </ul>
      <Link href="/remediation" className="mt-1 inline-block text-xs text-primary hover:underline">{t("autoFixSkip.toRemediation")}</Link>
    </div>
  );
}
