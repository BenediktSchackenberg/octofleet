"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime, formatNumber } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { SELECT_FIELD } from "@/components/ui/form-field";
import { SearchInput } from "@/components/ui/search-input";
import { Button } from "@/components/ui/button";
import { useConfirm, type ConfirmOptions } from "@/components/ui/confirm-dialog";
import { CopyButton } from "@/components/ui/copy-button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { LOADING, LoadedList, load, type Loaded } from "./loaded";
import { jobHref, stoppedHref } from "./host-key-approval";
import { BusyButton } from "@/components/ui/busy-button";

/** One decision of an entry: a key pinned for one name - by an account's Test or by a push job (`origin`; older pins
 * have none) -, or an imported known_hosts line */
type Decision = { source: Source; origin: "test" | "push" | "import" | "address" | null; host: string; by: string | null;
  at: string; pinned: boolean;
  /** origin "address": the name was trusted via the pin of this address (it resolves to it, the keys match) */
  address?: string | null };
/** One entry (push_host_keys.py): one key and one host with all its aliases - names, FQDN, addresses, patterns -
 * and every decision about it */
type HostKey = { key: string; kind: "host" | "ca" | "revoked"; pinned: boolean; source: Source; sources: Source[];
  aliases: string[]; keyType: string; fingerprint: string; by: string | null; users: string[]; decisions: Decision[];
  at: string; lastUsedAt: string | null; lastPushAt: string | null; lastTestAt: string | null;
  /** a revoked key: the hosts it was trusted for and who had trusted it - the record only, never matched */
  former: { hosts: string[]; trustedBy: { source: Source; by: string | null }[] } | null };
type Page = { total: number; rows: HostKey[]; keyTypes: string[] };
export type HostKeysSummary = { counts: Partial<Record<Source, number>>; trusted: number; revoked: number; total: number;
  mismatchJobs: number; revokedJobs?: number; mismatchDays: number;
  /** the newest jobs per reason (a few), to name their hosts and link to them */
  stoppedJobs?: { id: string; reason: "mismatch" | "revoked"; target: string }[] };

/** The jobs a host key stopped in the last days, in amber: by a key mismatch and by a revoked key apart. Each count
 * is a link to the affected jobs - one job: its Details; more: the job list filtered to them - and names the hosts
 * when there are only a few ("1 job stopped by a key mismatch on srv-01.example.com in the last 7 days"). */
/**
 * The amber counts of jobs a host key stopped, each a link to the jobs it counts: one job -> its Details, more -> the
 * installations filtered to that reason. The hosts are named when the summary lists every job of the count.
 */
export function stoppedJobLinks(summary: HostKeysSummary, k: (key: string, vars?: Record<string, string | number>) => string) {
  const parts = [["mismatchJobs", "mismatch", summary.mismatchJobs], ["revokedJobs", "revoked", summary.revokedJobs ?? 0]] as const;
  return parts.filter(([, , n]) => n > 0).map(([key, reason, n]) => {
    const jobs = (summary.stoppedJobs ?? []).filter((job) => job.reason === reason);
    const named = jobs.length === n;
    const text = named ? plural(k, `${key}On`, n, { days: summary.mismatchDays, hosts: jobs.map((job) => job.target).join(", ") })
      : plural(k, key, n, { days: summary.mismatchDays });
    return { key, text, href: n === 1 && jobs.length === 1 ? jobHref(jobs[0].id) : stoppedHref(reason) };
  });
}

function StoppedJobs({ summary, k }: { summary: HostKeysSummary; k: (key: string, vars?: Record<string, string | number>) => string }) {
  return <>{stoppedJobLinks(summary, k).map(({ key, text, href }) => (
    <span key={key} data-testid={`discovery-host-keys-${key}`}>{" - "}
      <Link className="underline decoration-amber-500/60 underline-offset-2 hover:decoration-amber-500" href={href}>
        <StateText tone="warn">{text}</StateText></Link></span>))}</>;
}

export const HOST_KEYS_HREF = "/settings/discovery/host-keys";
const PAGE = 50;
const SOURCES = ["hand", "first_use", "sshfp", "imported", "ca", "revoked"] as const;
type Source = (typeof SOURCES)[number];

/** "1 host key" / "2 host keys": the key `key` for any count but one, `${key}One` for one (as elsewhere in the app) */
export function plural(t: (key: string, vars?: Record<string, string | number>) => string, key: string, n: number,
  vars?: Record<string, string | number>) {
  return t(n === 1 ? `${key}One` : key, { n: formatNumber(n), ...vars });
}

/** The counts of the Trusted host keys page (its overview card and the line on the Client push page) */
export function useHostKeysSummary(version = 0): HostKeysSummary | null {
  const [summary, setSummary] = useState<HostKeysSummary | null>(null);
  useEffect(() => {
    let current = true;
    void load("/client-push/host-keys/summary", (r: HostKeysSummary) => (r?.counts ? r : null)).then((found) => { if (current) setSummary(found.data); });
    return () => { current = false; };
  }, [version]);
  return summary;
}

/** The counts as text: "2 approved by hand, 1 imported, 1 host CA, 1 revoked" (the overview card) */
export function hostKeysCountsText(t: (key: string, vars?: Record<string, string | number>) => string, summary: HostKeysSummary) {
  return SOURCES.filter((source) => !["first_use", "sshfp"].includes(source) || (summary.counts[source] ?? 0) > 0)
    .map((source) => t(`discovery.hostKeys.count.${source}`, { n: formatNumber(summary.counts[source] ?? 0) })).join(", ");
}

/** The counts as one line: "2 approved by hand, 1 imported, 1 host CA, 1 revoked"; jobs a mismatch stopped in amber */
export function HostKeysCounts({ summary }: { summary: HostKeysSummary }) {
  const { t } = useI18n();
  const k = (key: string, vars?: Record<string, string | number>) => t(`discovery.hostKeys.${key}`, vars);
  return (
    <span data-testid="discovery-host-keys-counts">
      {/* the automatic sources only once they occur: most installations never use them */}
      {SOURCES.filter((source) => !["first_use", "sshfp"].includes(source) || (summary.counts[source] ?? 0) > 0)
        .map((source) => plural(k, `count.${source}`, summary.counts[source] ?? 0)).join(", ")}
      <StoppedJobs summary={summary} k={k} />
    </span>
  );
}

/** Client push page: one line instead of the whole list - "2 trusted host keys, 1 revoked - Manage" (a revoked key is
 * not a trusted one) */
export function HostKeysLine() {
  const { t } = useI18n();
  const summary = useHostKeysSummary();
  return (
    <p className="text-sm" data-testid="discovery-host-keys-line">
      {summary ? `${plural(t, "discovery.hostKeys.lineTrusted", summary.trusted ?? 0)}, ${plural(t, "discovery.hostKeys.lineRevoked", summary.revoked ?? 0)}`
        : t("discovery.hostKeys.title")}{" - "}
      <Link className="underline hover:text-foreground" href={HOST_KEYS_HREF}>{t("discovery.hostKeys.manage")}</Link>
      {summary && <StoppedJobs summary={summary} k={(key, vars) => t(`discovery.hostKeys.${key}`, vars)} />}
    </p>
  );
}

/** A hashed known_hosts name stays hidden */
const shown = (alias: string, hashed: string) => (alias.startsWith("|1|") ? hashed : alias);

/** How each decision of an entry came about: "srv-01: Approved by hand, pinned by a Test (admin)", or for a name
 * trusted by its address's pin "srv-01: trusted via the pin of 192.0.2.96" (who approved that pin is on its line) */
function Decisions({ decisions, hashed }: { decisions: Decision[]; hashed: string }) {
  const { t } = useI18n();
  const k = (key: string, vars?: Record<string, string | number>) => t(`discovery.hostKeys.${key}`, vars);
  return (
    <ul className="text-muted-foreground" data-testid="discovery-host-key-decisions">
      {decisions.map((d, i) => d.origin === "address" && d.address
        ? <li key={i} data-testid="discovery-host-key-via-address">{k("decisionViaAddress", { host: shown(d.host, hashed), address: d.address })}</li>
        : <li key={i}>{k("decision", { host: shown(d.host, hashed), source: k(`sources.${d.source}`),
          origin: k(`origin.${d.origin ?? "unknown"}`) })}{d.by ? ` (${d.by})` : ""}</li>)}
    </ul>
  );
}

/** A revoked key's record: "Was trusted for srv-01, 192.0.2.96 - imported by admin; revoked by operator at ..." */
function Former({ row, hashed }: { row: HostKey; hashed: string }) {
  const { t } = useI18n();
  const k = (key: string, vars?: Record<string, string | number>) => t(`discovery.hostKeys.${key}`, vars);
  if (!row.former) return null;
  const ways = row.former.trustedBy.map((w) => w.by ? k(`former.way.${w.source}`, { by: w.by }) : k(`former.wayAuto.${w.source}`));
  return (
    <div className="text-xs text-muted-foreground" data-testid="discovery-host-key-former">
      {row.former.hosts.length > 0 && <div>{k("former.hosts", { hosts: row.former.hosts.map((a) => shown(a, hashed)).join(", ") })}</div>}
      <div>{[ways.join(", "), k("former.revoked", { by: row.users.join(", ") || "-", time: formatDateTime(row.at) })]
        .filter(Boolean).join("; ")}</div>
    </div>
  );
}

/** An entry's host: its first alias, the other names and addresses below it */
function Aliases({ aliases, hashed }: { aliases: string[]; hashed: string }) {
  const [first, ...others] = aliases.map((alias) => shown(alias, hashed));
  return (
    <>
      <div className="font-mono text-xs">{first}</div>
      {others.length > 0 && <div className="font-mono text-xs text-muted-foreground" data-testid="discovery-host-key-aliases">
        {others.join(", ")}</div>}
    </>
  );
}

/**
 * Every trust decision about SSH host keys in one table, paged on the server: one entry per key and host, with the
 * host's aliases (a Test against srv-01, a push to its FQDN and an imported line for its address are one entry) -
 * hand approvals, imported known_hosts lines, host CAs and revoked keys. Search by any alias, fingerprint or user;
 * filters by source and key type; sorted by date or last use. Forget (the whole entry: the next push asks again) and
 * Revoke (the key is refused everywhere), one entry or the chosen ones, each after a confirm.
 */
export function TrustedHostKeys({ canEdit, version, onChanged }: { canEdit: boolean; version: number; onChanged: () => void }) {
  const { t } = useI18n();
  const k = (key: string, vars?: Record<string, string | number>) => t(`discovery.hostKeys.${key}`, vars);
  // ?search=srv-01.example.com: a link from an installation the host key stopped ("Check host keys")
  const [search, setSearch] = useState(useSearchParams().get("search") ?? "");
  const [source, setSource] = useState("");
  const [keyType, setKeyType] = useState("");
  const [sort, setSort] = useState("date");
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<Loaded<Page>>(LOADING);
  const [chosen, setChosen] = useState<string[]>([]);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const { confirm, dialog } = useConfirm();
  const query = new URLSearchParams({ sort, limit: String(PAGE), offset: String(offset),
    ...(search ? { search } : {}), ...(source ? { source } : {}), ...(keyType ? { key_type: keyType } : {}) }).toString();
  // another search, filter, sort or page: Loading until its answer arrives (not the old rows and their count); a
  // reload of the same view after an action keeps the rows it replaces
  const shownQuery = useRef("");
  useEffect(() => {
    let current = true;
    if (shownQuery.current !== query) setPage(LOADING);
    void load(`/client-push/host-keys?${query}`, (r: Page) => r).then((found) => {
      if (!current) return;
      shownQuery.current = query;
      setPage(found);
    });
    return () => { current = false; };
  }, [query, version]);
  const filter = (change: () => void) => { change(); setOffset(0); setChosen([]); };
  const act = async (action: "forget" | "revoke", keys: string[]) => {
    const entries = (page.data?.rows ?? []).filter((row) => keys.includes(row.key));
    if (!entries.length || !(await confirm(confirmation(action, entries)))) return;
    const answer = await apiClient.richPost<{ forgotten?: number; revoked?: number }>(`/client-push/host-keys/${action}`, { keys },
      { showErrorToast: false });
    setResult(answer.ok ? { ok: true, text: plural(k, `done.${action}`, answer.data?.forgotten ?? answer.data?.revoked ?? 0) }
      : { ok: false, text: answer.error ?? "" });
    setChosen([]);
    onChanged();
  };
  const rows = page.data?.rows ?? [];
  const total = page.data?.total ?? 0;
  /** The confirm names the host(s) - every alias - and the fingerprint, and says what happens */
  const confirmation = (action: "forget" | "revoke", entries: HostKey[]): ConfirmOptions => {
    const hashed = k("hashed");
    const host = shown(entries[0].aliases[0] ?? "", hashed);
    const revoked = entries.every((row) => row.kind === "revoked");
    const title = entries.length > 1 ? k(`confirm.${action}TitleMany`, { n: formatNumber(entries.length) })
      : action === "forget" && revoked ? k("confirm.forgetRevokedTitle", { fingerprint: entries[0].fingerprint })
        : k(`confirm.${action}Title`, { host });
    return {
      title, confirmLabel: k(action), tone: action === "revoke" ? "danger" : "default", testId: "discovery-host-keys-confirm",
      body: <>
        <ul className="max-h-60 space-y-2 overflow-y-auto" data-testid="discovery-host-keys-confirm-entries">
          {entries.slice(0, 10).map((row) => <li key={row.key}>
            {/* a revoked key's hosts are "*": name the hosts it was trusted for (its record), not the pattern */}
            <div className="font-mono text-foreground [overflow-wrap:anywhere]">{row.kind === "revoked"
              ? (row.former?.hosts.length ? k("confirm.revokedFor", { hosts: row.former.hosts.map((a) => shown(a, hashed)).join(", ") })
                : k("confirm.revokedEverywhere"))
              : row.aliases.map((a) => shown(a, hashed)).join(", ")}</div>
            <div className="font-mono text-xs [overflow-wrap:anywhere]">{row.keyType} {row.fingerprint}</div></li>)}
        </ul>
        {entries.length > 10 && <p>{plural(k, "confirm.more", entries.length - 10)}</p>}
        <p>{k(action === "forget" && revoked ? "confirm.forgetRevokedEffect" : `confirm.${action}Effect`)}</p>
      </>,
    };
  };

  return (
    <div className="space-y-3" data-testid="discovery-host-keys">
      {dialog}
      <div className="flex flex-wrap items-center gap-2">
        <SearchInput value={search} onChange={(value) => filter(() => setSearch(value))} label={k("search")} className="w-80"
          testId="discovery-host-keys-search" />
        <select aria-label={k("source")} className={SELECT_FIELD} value={source} onChange={(e) => filter(() => setSource(e.target.value))}
          data-testid="discovery-host-keys-source">
          <option value="">{k("allSources")}</option>
          {SOURCES.map((s) => <option key={s} value={s}>{k(`sources.${s}`)}</option>)}
        </select>
        <select aria-label={k("keyType")} className={SELECT_FIELD} value={keyType} onChange={(e) => filter(() => setKeyType(e.target.value))}>
          <option value="">{k("allKeyTypes")}</option>
          {(page.data?.keyTypes ?? []).map((type) => <option key={type} value={type}>{type}</option>)}
        </select>
        <select aria-label={k("sort")} className={SELECT_FIELD} value={sort} onChange={(e) => filter(() => setSort(e.target.value))}>
          <option value="date">{k("sortDate")}</option>
          <option value="last_used">{k("sortLastUsed")}</option>
          <option value="host">{k("sortHost")}</option>
        </select>
      </div>
      {canEdit && chosen.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-md border bg-muted/40 px-3 py-2 text-sm" data-testid="discovery-host-keys-bulk">
          <span>{plural(k, "chosen", chosen.length)}</span>
          <BusyButton size="sm" variant="outline" onAction={() => act("forget", chosen)}>{k("forget")}</BusyButton>
          <BusyButton size="sm" variant="outline" className="text-red-600 dark:text-red-500" onAction={() => act("revoke", chosen)}>{k("revoke")}</BusyButton>
          <Button size="sm" variant="ghost" onClick={() => setChosen([])}>{t("common.cancel")}</Button>
        </div>)}
      {result && <p role={result.ok ? "status" : "alert"} className="text-sm" data-testid="discovery-host-keys-result">
        <StateText tone={result.ok ? "good" : "bad"}>{result.text}</StateText></p>}
      <LoadedList list={page.data ? { data: rows, error: page.error } : { data: null, error: page.error }}
        empty={search || source || keyType ? k("noMatches") : k("empty")} testId="discovery-host-keys">{(items) => (
        <Table>
          <TableHeader><TableRow>
            {canEdit && <TableHead className="w-8"><input type="checkbox" aria-label={k("chooseAll")} data-testid="discovery-host-keys-choose-all"
              checked={items.length > 0 && items.every((row) => chosen.includes(row.key))}
              onChange={(e) => setChosen(e.target.checked ? items.map((row) => row.key) : [])} /></TableHead>}
            <TableHead>{k("hosts")}</TableHead><TableHead>{k("fingerprint")}</TableHead><TableHead>{k("source")}</TableHead>
            <TableHead>{k("added")}</TableHead><TableHead>{k("lastUsed")}</TableHead>
            <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map((row) => (
              <TableRow key={row.key} data-testid={`discovery-host-key-${row.key}`}>
                {canEdit && <TableCell><input type="checkbox" aria-label={k("choose", { host: shown(row.aliases[0] ?? "", k("hashed")) })} checked={chosen.includes(row.key)}
                  onChange={(e) => setChosen((list) => e.target.checked ? [...list, row.key] : list.filter((key) => key !== row.key))} /></TableCell>}
                <TableCell className="max-w-72 whitespace-normal [overflow-wrap:anywhere]" data-testid="discovery-host-key-hosts">
                  <Aliases aliases={row.aliases} hashed={k("hashed")} />
                  {row.kind === "revoked" && <Former row={row} hashed={k("hashed")} />}</TableCell>
                <TableCell className="whitespace-normal text-xs">
                  <div className="font-mono [overflow-wrap:anywhere]">{row.keyType}</div>
                  <div className="flex flex-wrap items-center gap-2"><span className="font-mono [overflow-wrap:anywhere]">{row.fingerprint}</span>
                    <CopyButton text={row.fingerprint} ariaLabel={k("copy", { host: shown(row.aliases[0] ?? "", k("hashed")) })} /></div></TableCell>
                <TableCell className="whitespace-normal text-xs">
                  <div data-testid="discovery-host-key-source">{row.kind === "revoked" ? <StateText tone="bad">{k("sources.revoked")}</StateText>
                    : row.sources.map((source) => k(`sources.${source}`)).join(", ")}</div>
                  {row.kind === "host" && <Decisions decisions={row.decisions} hashed={k("hashed")} />}</TableCell>
                <TableCell className="whitespace-normal text-xs">{formatDateTime(row.at)}{row.users.length > 0 ? <div className="text-muted-foreground">{row.users.join(", ")}</div> : null}</TableCell>
                <TableCell className="whitespace-normal text-xs" data-testid="discovery-host-key-used">
                  {row.lastPushAt && <div>{k("lastPush", { time: formatDateTime(row.lastPushAt) })}</div>}
                  {row.lastTestAt && <div>{k("lastTest", { time: formatDateTime(row.lastTestAt) })}</div>}
                  {!row.lastPushAt && !row.lastTestAt && (row.lastUsedAt ? formatDateTime(row.lastUsedAt)
                    : <span className="text-muted-foreground">{k("never")}</span>)}</TableCell>
                <TableCell className="text-right">
                  {canEdit && <div className="flex justify-end gap-2">
                    <BusyButton size="sm" variant="outline" onAction={() => act("forget", [row.key])}>{k("forget")}</BusyButton>
                    {row.kind !== "revoked" && <BusyButton size="sm" variant="outline" className="text-red-600 dark:text-red-500"
                      onAction={() => act("revoke", [row.key])}>{k("revoke")}</BusyButton>}
                  </div>}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}</LoadedList>
      {/* the count only once it is known: "0 entries" before the answer would say something that is not true */}
      {page.data !== null && <div className="flex items-center gap-2 text-sm">
        <span className="text-muted-foreground" data-testid="discovery-host-keys-count">{plural(k, "total", total)}</span>
        <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => { setOffset(Math.max(0, offset - PAGE)); setChosen([]); }}>
          {t("common.previous")}</Button>
        <Button size="sm" variant="outline" disabled={offset + PAGE >= total} onClick={() => { setOffset(offset + PAGE); setChosen([]); }}>
          {t("common.next")}</Button>
      </div>}
    </div>
  );
}
