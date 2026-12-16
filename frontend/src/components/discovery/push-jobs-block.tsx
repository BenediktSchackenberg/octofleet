"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { EXAMPLES } from "@/components/discovery/examples";
import { LOADING, LoadedList, load, type Loaded } from "@/components/discovery/loaded";
import { PushState, type PushJob } from "@/components/discovery/push-state";

type Job = PushJob & { host_id: string; hostname: string | null; fqdn: string | null; ip: string | null; created_at: string };
type Account = { id: string; name: string; kind: string };

/**
 * The agent installations (client push jobs), newest first, with their state and actions. On Settings -> Discovery
 * with the form to install on an address that is not in the Discovered list (`manual`), and on the Jobs page.
 */
const fetchPushJobs = () => load("/client-push/jobs", (r: { jobs: Job[] }) => r.jobs);

export function PushJobsBlock({ manual = false, testId = "push-jobs", title }: {
  manual?: boolean; testId?: string;
  /** with a title (the Jobs page), the block shows only when there are installations - or their load failed */
  title?: string;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const { hasPermission } = useAuth();
  const canPush = hasPermission("nodes:push");
  const [jobs, setJobs] = useState<Loaded<Job[]>>(LOADING);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [accountId, setAccountId] = useState("");
  const [target, setTarget] = useState("");

  const reload = useCallback(async () => { setJobs(await fetchPushJobs()); }, []);
  // state is set in the callback, never in the effect
  useEffect(() => {
    let live = true;
    void fetchPushJobs().then((list) => { if (live) setJobs(list); });
    return () => { live = false; };
  }, []);
  useEffect(() => {
    if (!manual || !canPush) return;
    void load("/discovery/credentials", (r: { credentials: Account[] }) => r.credentials.filter((c) => c.kind === "ssh"))
      .then((list) => setAccounts(list.data ?? []));
  }, [manual, canPush]);

  const pushManual = async () => {
    if (await apiClient.post("/client-push/manual", { credentialId: accountId, transport: "ssh", target: target.trim() })) {
      setTarget("");
      await reload();
    }
  };

  if (title && (jobs.data === null || jobs.data.length === 0) && jobs.error === null) return null;
  return (
    <div className="space-y-4" data-testid={title ? testId : undefined}>
      {title && <h2 className="text-lg font-semibold">{title}</h2>}
      {manual && canPush && (
        <div className="flex flex-wrap items-start gap-4">
          <FormField label={t("discovery.installAccount")} htmlFor={`${testId}-account`} className="w-64"
            help={accounts.length === 0 ? t("discovery.noSshAccount") : t("discovery.installAccountHelp")}>
            <select id={`${testId}-account`} className={`${SELECT_FIELD} w-full`} value={accountId}
              onChange={(ev) => setAccountId(ev.target.value)}>
              <option value="">{t("discovery.selectAccount")}</option>
              {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
            </select>
          </FormField>
          <FormField label={t("discovery.manualTarget")} htmlFor={`${testId}-target`} help={t("discovery.manualTargetHelp")} className="w-80">
            <Input id={`${testId}-target`} value={target} placeholder={EXAMPLES.manualTarget} onChange={(ev) => setTarget(ev.target.value)} />
          </FormField>
          <Button className="mt-6" variant="outline" disabled={!accountId || !target.trim()} onClick={() => void pushManual()}>
            {t("discovery.install")}</Button>
        </div>
      )}
      <LoadedList list={jobs} empty={t("discovery.noJobs")} testId={testId}>{(items) => (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{t("discovery.host")}</TableHead><TableHead>{t("discovery.transport")}</TableHead>
            <TableHead>{d("queuedAt")}</TableHead><TableHead>{t("discovery.state")}</TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map((job) => (
              <TableRow key={job.id} data-testid={`push-job-${job.id}`}>
                <TableCell className="font-medium">
                  <Link className="hover:underline" href={`/discovered?search=${encodeURIComponent(job.ip || job.fqdn || job.hostname || "")}`}>
                    {job.fqdn || job.hostname || job.ip}</Link></TableCell>
                <TableCell>{job.transport.toUpperCase()}</TableCell>
                <TableCell>{formatDateTime(job.created_at)}</TableCell>
                <TableCell className="max-w-96 whitespace-normal text-xs"><PushState job={job} canPush={canPush} onChanged={reload}
                  target={job.fqdn || job.hostname || job.ip || undefined} /></TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}</LoadedList>
    </div>
  );
}
