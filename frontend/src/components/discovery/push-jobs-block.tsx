"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { EXAMPLES } from "@/components/discovery/examples";
import { LOADING, LoadedList, load, type Loaded } from "@/components/discovery/loaded";
import { StateText } from "@/components/ui/facts";
import { FINAL_PUSH_STATES, PushState, type PushJob } from "@/components/discovery/push-state";
import { BusyButton } from "@/components/ui/busy-button";

type Job = PushJob & { host_id: string; hostname: string | null; fqdn: string | null; ip: string | null; created_at: string };
type Account = { id: string; name: string; kind: string };
/** The API's 409 when the target already has an agent (client_push.has_agent) */
type HasAgent = { code: "has_agent"; target: string; node: { id: string; hostname: string } };
const hasAgent = (detail: unknown): detail is HasAgent =>
  !!detail && typeof detail === "object" && (detail as { code?: unknown }).code === "has_agent";

/** "192.0.2.96 already has an agent: srv-01" - the node by its name, linked by its id */
function HasAgentText({ detail }: { detail: HasAgent }) {
  const { t } = useI18n();
  const [before, after = ""] = t("discovery.hasAgent", { target: detail.target }).split("{node}");
  return <>{before}<Link className="underline hover:text-foreground" href={`/nodes/${encodeURIComponent(detail.node.id)}`}>
    {detail.node.hostname}</Link>{after}</>;
}

/** First reload after 3 s, then 1.5 times longer each time nothing changed, at most a minute */
const POLL_FIRST = 3000;
const POLL_MAX = 60000;

const fetchPushJobs = (stopped?: string | null) =>
  load(`/client-push/jobs${stopped ? `?stopped=${stopped}` : ""}`, (r: { jobs: Job[] }) => r.jobs);

/**
 * The agent installations (client push jobs), newest first, with their state and actions. On Settings -> Discovery
 * with the form to install on an address that is not in the Discovered list (`manual`), and on the Jobs page.
 * While a job is not final the list reloads itself (backing off, stopping when all are final); a job that waits for
 * a host key approval stands out. `accounts`: the page's installation accounts, so one added on the page is offered
 * at once (without it the block loads them itself); `null` while the page still loads them - the select says
 * "Loading accounts" and fills when they arrive.
 */
export function PushJobsBlock({ manual = false, testId = "push-jobs", title, accounts: pageAccounts }: {
  manual?: boolean; testId?: string; accounts?: Account[] | null;
  /** with a title (the Jobs page), the block shows only when there are installations - or their load failed */
  title?: string;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const { hasPermission } = useAuth();
  const canPush = hasPermission("discovery:push");
  const [jobs, setJobs] = useState<Loaded<Job[]>>(LOADING);
  // ?approve=<job>: the link of the bell, the Tasks page and an event opens that job's approval dialog
  const params = useSearchParams();
  const approveId = params.get("approve");
  // ?job=<id>: that installation's Details open (one job a host key stopped); ?stopped=mismatch|revoked: only the
  // installations a host key stopped for that reason in the last days (the links of the amber counts)
  const detailsId = params.get("job");
  const stoppedParam = params.get("stopped");
  const stopped = stoppedParam === "mismatch" || stoppedParam === "revoked" ? stoppedParam : null;
  // a dialog opened by ?job= or ?approve= was closed: the parameter goes, so the same link opens it again
  const router = useRouter();
  const pathname = usePathname();
  const dropLink = useCallback(() => {
    const next = new URLSearchParams(params.toString());
    next.delete("job");
    next.delete("approve");
    const query = next.toString();
    router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
  }, [params, pathname, router]);
  const [ownAccounts, setAccounts] = useState<Account[] | null>(null);
  const given = pageAccounts === undefined ? ownAccounts : pageAccounts;
  const accountsLoading = given === null;
  const accounts = (given ?? []).filter((a) => a.kind === "ssh");
  const [accountId, setAccountId] = useState("");
  const [target, setTarget] = useState("");
  // why the install did not start, in the form: "... already has an agent: <node>" or the API's words
  const [refused, setRefused] = useState<{ detail?: HasAgent; text?: string } | null>(null);

  const reload = useCallback(async () => { setJobs(await fetchPushJobs(stopped)); }, [stopped]);
  // state is set in the callback, never in the effect; an answer for another filter is dropped
  useEffect(() => {
    let live = true;
    void fetchPushJobs(stopped).then((list) => { if (live) setJobs(list); });
    return () => { live = false; };
  }, [stopped]);
  // while a job can still change: reload, backing off while nothing changes
  const delay = useRef(POLL_FIRST);
  const last = useRef("");
  useEffect(() => {
    const list = jobs.data ?? [];
    const now = list.map((job) => `${job.id}:${job.status}:${job.step}:${job.updated_at ?? ""}`).join(",");
    delay.current = now !== last.current ? POLL_FIRST : Math.min(POLL_MAX, delay.current * 1.5);
    last.current = now;
    if (!list.some((job) => !FINAL_PUSH_STATES.includes(job.status))) return;
    const timer = setTimeout(() => void reload(), delay.current);
    return () => clearTimeout(timer);
  }, [jobs, reload]);
  useEffect(() => {
    if (!manual || !canPush || pageAccounts !== undefined) return;
    void load("/discovery/credentials", (r: { credentials: Account[] }) => r.credentials.filter((c) => c.kind === "ssh"))
      .then((list) => setAccounts(list.data ?? []));
  }, [manual, canPush, pageAccounts]);

  // every waiting job against the imported known_hosts entries and host CAs
  const [approval, setApproval] = useState<string | null>(null);
  const approveKnown = async () => {
    const answer = await apiClient.richPost<{ approved: number; refused: number; queued: number; waiting: number }>(
      "/client-push/jobs/approve-known", {}, { showErrorToast: false });
    setApproval(answer.ok && answer.data ? t("discovery.knownHosts.approvedWaiting", answer.data) : answer.error);
    await reload();
  };
  const pushManual = async () => {
    setRefused(null);
    const answer = await apiClient.richPost("/client-push/manual", { credentialId: pickedAccount, transport: "ssh", target: target.trim() },
      { showErrorToast: false });
    if (answer.ok) {
      setTarget("");
      await reload();
      return;
    }
    setRefused(hasAgent(answer.detail) ? { detail: answer.detail } : { text: answer.error ?? "" });
  };

  // an account deleted meanwhile is no longer picked
  const pickedAccount = accounts.some((a) => a.id === accountId) ? accountId : "";
  const waiting = (jobs.data ?? []).filter((job) => job.status === "awaiting_host_key").length;
  if (title && (jobs.data === null || jobs.data.length === 0) && jobs.error === null) return null;
  return (
    <div className="space-y-4" data-testid={title ? testId : undefined}>
      {title && <h2 className="text-lg font-semibold">{title}</h2>}
      {manual && canPush && (
        <div className="flex flex-wrap items-start gap-4">
          <FormField label={t("discovery.installAccount")} htmlFor={`${testId}-account`} className="w-64"
            help={accountsLoading ? undefined : accounts.length === 0 ? t("discovery.noSshAccount") : t("discovery.installAccountHelp")}>
            <select id={`${testId}-account`} className={`${SELECT_FIELD} w-full`} value={accountId} disabled={accountsLoading}
              onChange={(ev) => setAccountId(ev.target.value)}>
              <option value="">{t(accountsLoading ? "discovery.loadingAccounts" : "discovery.selectAccount")}</option>
              {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
            </select>
          </FormField>
          <FormField label={t("discovery.manualTarget")} htmlFor={`${testId}-target`} help={t("discovery.manualTargetHelp")} className="w-80">
            <Input id={`${testId}-target`} value={target} placeholder={EXAMPLES.manualTarget}
              onChange={(ev) => { setTarget(ev.target.value); setRefused(null); }} />
          </FormField>
          <BusyButton className="mt-6" variant="outline" disabled={!pickedAccount || !target.trim()} onAction={() => pushManual()}>
            {t("discovery.install")}</BusyButton>
          {(!pickedAccount || !target.trim()) && <p className="mt-8 text-sm text-muted-foreground" data-testid={`${testId}-missing`}>
            {!pickedAccount && !target.trim() ? t("discovery.installMissingBoth")
              : !pickedAccount ? t("discovery.installMissingAccount") : t("discovery.installMissingHost")}</p>}
          {refused && <p role="alert" className="mt-8 text-sm" data-testid={`${testId}-refused`}>
            <StateText tone={refused.detail ? "warn" : "bad"}>{refused.detail ? <HasAgentText detail={refused.detail} /> : refused.text}</StateText></p>}
        </div>
      )}
      {waiting > 0 && <div className="flex flex-wrap items-center gap-3 text-sm" role="status" data-testid={`${testId}-waiting`}>
        <StateText tone="warn">{t(waiting === 1 ? "discovery.waitingApprovalOne" : "discovery.waitingApproval", { n: waiting })}</StateText>
        {canPush && <BusyButton size="sm" variant="outline" onAction={() => approveKnown()} data-testid={`${testId}-approve-known`}>
          {t("discovery.knownHosts.approveWaiting")}</BusyButton>}
        {approval && <span data-testid={`${testId}-approve-known-result`}>{approval}</span>}</div>}
      {stopped && <p className="text-sm" role="status" data-testid={`${testId}-stopped-filter`}>
        <StateText tone="warn">{t(`discovery.stoppedFilter.${stopped}`)}</StateText>{" - "}
        <Link className="underline hover:text-foreground" href="/settings/discovery/push" scroll={false}>
          {t("discovery.stoppedFilter.all")}</Link></p>}
      <LoadedList list={jobs} empty={t("discovery.noJobs")} testId={testId}>{(items) => (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{t("discovery.host")}</TableHead><TableHead>{t("discovery.transport")}</TableHead>
            <TableHead>{d("queuedAt")}</TableHead><TableHead>{t("discovery.state")}</TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map((job) => (
              <TableRow key={job.id} data-testid={`push-job-${job.id}`}
                className={job.status === "awaiting_host_key" ? "bg-amber-500/10 shadow-[inset_3px_0_0_rgb(245_158_11)]" : undefined}>
                <TableCell className="font-medium">
                  <Link className="hover:underline" href={`/discovered?search=${encodeURIComponent(job.ip || job.fqdn || job.hostname || "")}`}>
                    {job.fqdn || job.hostname || job.ip}</Link></TableCell>
                <TableCell>{job.transport.toUpperCase()}</TableCell>
                <TableCell>{formatDateTime(job.created_at)}</TableCell>
                <TableCell className="max-w-96 whitespace-normal text-xs"><PushState job={job} canPush={canPush} onChanged={reload}
                  target={job.fqdn || job.hostname || job.ip || undefined} openApproval={job.id === approveId}
                  openDetails={job.id === detailsId} onLinkClosed={dropLink} /></TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}</LoadedList>
    </div>
  );
}
