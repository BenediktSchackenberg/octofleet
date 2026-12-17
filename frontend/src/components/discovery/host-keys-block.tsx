"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime, formatNumber } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { SELECT_FIELD } from "@/components/ui/form-field";
import { SearchInput } from "@/components/ui/search-input";
import { Button } from "@/components/ui/button";
import { CopyButton } from "@/components/ui/copy-button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { LOADING, LoadedList, load, type Loaded } from "./loaded";

/** One decision of an entry: a key pinned for one name - by an account's Test or by a push job (`origin`; older pins
 * have none) -, or an imported known_hosts line */
type Decision = { source: Source; origin: "test" | "push" | "import" | null; host: string; by: string | null; at: string;
  pinned: boolean };
/** One entry (push_host_keys.py): one key and one host with all its aliases - names, FQDN, addresses, patterns -
 * and every decision about it */
type HostKey = { key: string; kind: "host" | "ca" | "revoked"; pinned: boolean; source: Source; sources: Source[];
  aliases: string[]; keyType: string; fingerprint: string; by: string | null; users: string[]; decisions: Decision[];
  at: string; lastUsedAt: string | null; lastPushAt: string | null; lastTestAt: string | null };
type Page = { total: number; rows: HostKey[]; keyTypes: string[] };
export type HostKeysSummary = { counts: Partial<Record<Source, number>>; total: number; mismatchJobs: number;
  mismatchDays: number };

export const HOST_KEYS_HREF = "/settings/discovery/host-keys";
const PAGE = 50;
const SOURCES = ["hand", "first_use", "sshfp", "imported", "ca", "revoked"] as const;
type Source = (typeof SOURCES)[number];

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

/** The counts as one line: "2 approved by hand, 1 imported, 1 host CA, 1 revoked"; jobs a mismatch stopped in amber */
export function HostKeysCounts({ summary }: { summary: HostKeysSummary }) {
  const { t } = useI18n();
  const k = (key: string, vars?: Record<string, string | number>) => t(`discovery.hostKeys.${key}`, vars);
  return (
    <span data-testid="discovery-host-keys-counts">
      {/* the automatic sources only once they occur: most installations never use them */}
      {SOURCES.filter((source) => !["first_use", "sshfp"].includes(source) || (summary.counts[source] ?? 0) > 0)
        .map((source) => k(`count.${source}`, { n: formatNumber(summary.counts[source] ?? 0) })).join(", ")}
      {summary.mismatchJobs > 0 && <>{" - "}<StateText tone="warn">{k("mismatchJobs", { n: summary.mismatchJobs, days: summary.mismatchDays })}</StateText></>}
    </span>
  );
}

/** Client push page: one line instead of the whole list - "N trusted host keys - Manage" */
export function HostKeysLine() {
  const { t } = useI18n();
  const summary = useHostKeysSummary();
  return (
    <p className="text-sm" data-testid="discovery-host-keys-line">
      {summary ? t("discovery.hostKeys.line", { n: formatNumber(summary.total) }) : t("discovery.hostKeys.title")}{" - "}
      <Link className="underline hover:text-foreground" href={HOST_KEYS_HREF}>{t("discovery.hostKeys.manage")}</Link>
      {summary && summary.mismatchJobs > 0 && <>{" - "}<StateText tone="warn">
        {t("discovery.hostKeys.mismatchJobs", { n: summary.mismatchJobs, days: summary.mismatchDays })}</StateText></>}
    </p>
  );
}

/** A hashed known_hosts name stays hidden */
const shown = (alias: string, hashed: string) => (alias.startsWith("|1|") ? hashed : alias);

/** How each decision of an entry came about: "srv-01: Approved by hand, pinned by a Test (admin)" */
function Decisions({ decisions, hashed }: { decisions: Decision[]; hashed: string }) {
  const { t } = useI18n();
  const k = (key: string, vars?: Record<string, string | number>) => t(`discovery.hostKeys.${key}`, vars);
  return (
    <ul className="text-muted-foreground" data-testid="discovery-host-key-decisions">
      {decisions.map((d, i) => <li key={i}>{k("decision", { host: shown(d.host, hashed), source: k(`sources.${d.source}`),
        origin: k(`origin.${d.origin ?? "unknown"}`) })}{d.by ? ` (${d.by})` : ""}</li>)}
    </ul>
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
  const query = new URLSearchParams({ sort, limit: String(PAGE), offset: String(offset),
    ...(search ? { search } : {}), ...(source ? { source } : {}), ...(keyType ? { key_type: keyType } : {}) }).toString();
  useEffect(() => {
    let current = true;
    void load(`/client-push/host-keys?${query}`, (r: Page) => r).then((found) => { if (current) setPage(found); });
    return () => { current = false; };
  }, [query, version]);
  const filter = (change: () => void) => { change(); setOffset(0); setChosen([]); };
  const act = async (action: "forget" | "revoke", keys: string[]) => {
    if (!keys.length || !window.confirm(k(`confirm.${action}`, { n: keys.length }))) return;
    const answer = await apiClient.richPost<{ forgotten?: number; revoked?: number }>(`/client-push/host-keys/${action}`, { keys },
      { showErrorToast: false });
    setResult(answer.ok ? { ok: true, text: k(`done.${action}`, { n: answer.data?.forgotten ?? answer.data?.revoked ?? 0 }) }
      : { ok: false, text: answer.error ?? "" });
    setChosen([]);
    onChanged();
  };
  const rows = page.data?.rows ?? [];
  const total = page.data?.total ?? 0;

  return (
    <div className="space-y-3" data-testid="discovery-host-keys">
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
          <span>{k("chosen", { n: chosen.length })}</span>
          <Button size="sm" variant="outline" onClick={() => void act("forget", chosen)}>{k("forget")}</Button>
          <Button size="sm" variant="outline" className="text-red-600 dark:text-red-500" onClick={() => void act("revoke", chosen)}>{k("revoke")}</Button>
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
                  <Aliases aliases={row.aliases} hashed={k("hashed")} /></TableCell>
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
                    <Button size="sm" variant="outline" onClick={() => void act("forget", [row.key])}>{k("forget")}</Button>
                    {row.kind !== "revoked" && <Button size="sm" variant="outline" className="text-red-600 dark:text-red-500"
                      onClick={() => void act("revoke", [row.key])}>{k("revoke")}</Button>}
                  </div>}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}</LoadedList>
      <div className="flex items-center gap-2 text-sm">
        <span className="text-muted-foreground" data-testid="discovery-host-keys-count">{k("total", { n: formatNumber(total) })}</span>
        <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => { setOffset(Math.max(0, offset - PAGE)); setChosen([]); }}>
          {t("common.previous")}</Button>
        <Button size="sm" variant="outline" disabled={offset + PAGE >= total} onClick={() => { setOffset(offset + PAGE); setChosen([]); }}>
          {t("common.next")}</Button>
      </div>
    </div>
  );
}
