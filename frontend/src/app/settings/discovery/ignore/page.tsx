"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { EyeOff, Hand } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { formatDate, formatNumber } from "@/lib/format";
import { BackToSettings } from "@/components/ui/BackToSettings";
import { PageHeader } from "@/components/ui/PageHeader";
import { Section, StateText } from "@/components/ui/facts";
import { SELECT_FIELD } from "@/components/ui/form-field";
import { SearchInput } from "@/components/ui/search-input";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { load } from "@/components/discovery/loaded";
import { IgnoreRuleEditor, IgnoreRuleList, IGNORE_SOURCES, useConditions, type IgnoreDraft, type IgnoreRule }
  from "@/components/discovery/ignore-rules-block";
import { BusyButton } from "@/components/ui/busy-button";

type ByHand = { key: string; origin: string; id: string; fqdn: string | null; hostname: string | null; ip: string | null;
  source: string; kind: string | null; ignoredBy: { at: string; by: string | null } | null };
const PAGE = 50;

/**
 * Settings -> Discovery -> Ignore: the ignore rules (each with what it hides now), and apart from them the rows
 * ignored one by one - who, when, "Show again". Fleet -> Discovered's "Ignore similar" opens the add panel with the
 * row's subnet, kind and method (?add=1&row=&cidr=&kind=&source=&device=).
 */
export default function DiscoveryIgnorePage() {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("discovery:manage");
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const conditions = useConditions();
  const [rules, setRules] = useState<IgnoreRule[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const [panel, setPanel] = useState<{ draft: IgnoreDraft; key: number } | null>(null);
  const [search, setSearch] = useState("");
  const [state, setState] = useState("");
  const [byHand, setByHand] = useState<{ rows: ByHand[]; total: number } | null>(null);
  const [handSearch, setHandSearch] = useState("");
  const [handSource, setHandSource] = useState("");
  const [offset, setOffset] = useState(0);
  const reload = () => setVersion((v) => v + 1);

  useEffect(() => {
    let current = true;
    void load("/discovery/ignore-rules", (r: { rules: IgnoreRule[] }) => r.rules).then((found) => {
      if (!current) return;
      setRules(found.data);
      setError(found.error);
    });
    return () => { current = false; };
  }, [version]);
  const handQuery = new URLSearchParams({ view: "ignored_by_hand", sort: "last_seen", limit: String(PAGE), offset: String(offset) });
  if (handSearch) handQuery.set("search", handSearch);
  if (handSource) handQuery.set("source", handSource);
  const handKey = handQuery.toString();
  useEffect(() => {
    let current = true;
    void load(`/discovered?${handKey}`, (r: { rows: ByHand[]; total: number }) => r).then((found) => {
      if (current) setByHand(found.data);
    });
    return () => { current = false; };
  }, [handKey, version]);

  const fromRow = params.get("add") === "1";
  const shown = panel ?? (fromRow ? { draft: { cidr: params.get("cidr") ?? undefined, kind: params.get("kind") ?? undefined,
    source: params.get("source") ?? undefined, namePattern: params.get("pattern") ?? undefined,
    device: params.get("device") ?? undefined }, key: 0 } : null);
  const close = () => {
    setPanel(null);
    if (fromRow) router.replace(pathname, { scroll: false });
  };
  const visible = useMemo(() => (rules ?? []).filter((rule) =>
    (!search || `${rule.name} ${conditions(rule)}`.toLowerCase().includes(search.toLowerCase()))
    && (!state || (state === "on") === rule.enabled)), [rules, search, state, conditions]);
  const showAgain = async (row: ByHand) => {
    if (await apiClient.patch(`/discovered/${row.origin}/${row.id}/ignore`, { ignored: false })) reload();
  };

  return (
    <div className="p-6 space-y-6">
      <div>
        <BackToSettings href="/settings/discovery" label={t("discovery.settingsTitle")} />
        <PageHeader title={d("ignoreRules.title")} description={d("ignoreRules.note")}
          actions={canEdit ? <Button size="sm" onClick={() => setPanel({ draft: {}, key: Date.now() })}>{d("ignoreRules.add")}</Button> : undefined} />
      </div>
      <Section title={d("ignoreRules.rulesTitle")} icon={EyeOff} testId="discovery-ignore-rules-section">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <SearchInput value={search} onChange={setSearch} label={d("ignoreRules.search")} className="w-72" testId="discovery-ignore-search" />
          <select aria-label={d("rules.state")} className={SELECT_FIELD} value={state} onChange={(e) => setState(e.target.value)}>
            <option value="">{d("rules.anyState")}</option>
            <option value="on">{d("rules.on")}</option>
            <option value="off">{d("rules.off")}</option>
          </select>
        </div>
        {error && <p role="alert" className="text-sm"><StateText tone="bad">{error}</StateText></p>}
        {rules && <IgnoreRuleList rules={visible} canEdit={canEdit} onChanged={reload}
          onEdit={(rule) => setPanel({ draft: { rule }, key: Date.now() })} />}
      </Section>
      <Section title={d("ignoreRules.byHandTitle")} icon={Hand} testId="discovery-ignored-by-hand">
        <p className="mb-3 max-w-4xl text-sm text-muted-foreground">{d("ignoreRules.byHandNote")}</p>
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <SearchInput value={handSearch} onChange={(v) => { setHandSearch(v); setOffset(0); }} label={d("search")} className="w-72"
            testId="discovery-by-hand-search" />
          <select aria-label={d("source")} className={SELECT_FIELD} value={handSource} onChange={(e) => { setHandSource(e.target.value); setOffset(0); }}>
            <option value="">{d("allSources")}</option>
            {IGNORE_SOURCES.map((s) => <option key={s} value={s}>{d(`sources.${s}`)}</option>)}
          </select>
        </div>
        {byHand && byHand.rows.length === 0 && <p className="text-sm text-muted-foreground" data-testid="discovery-by-hand-empty">{d("ignoreRules.byHandNone")}</p>}
        {byHand && byHand.rows.length > 0 && <Table>
          <TableHeader><TableRow>
            <TableHead>{d("device")}</TableHead><TableHead>{d("kind")}</TableHead><TableHead>{d("source")}</TableHead>
            <TableHead>{d("ignoreRules.ignoredByColumn")}</TableHead>
            <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {byHand.rows.map((row) => (
              <TableRow key={row.key} data-testid={`discovery-by-hand-${row.key}`}>
                <TableCell><Link className="underline hover:text-foreground" href={`/discovered?row=${row.id}`}>
                  {row.fqdn || row.hostname || row.ip || row.id}</Link></TableCell>
                <TableCell>{d(`kinds.${row.kind ?? "unknown"}`)}</TableCell>
                <TableCell>{d(`sources.${row.source}`)}</TableCell>
                <TableCell className="text-xs">{row.ignoredBy
                  ? d("ignoreRules.ignoredBy", { by: row.ignoredBy.by ?? "-", date: formatDate(row.ignoredBy.at) })
                  : <span className="text-muted-foreground">{d("ignoreRules.ignoredBefore")}</span>}</TableCell>
                <TableCell className="text-right">{canEdit &&
                  <BusyButton size="sm" variant="outline" onAction={() => showAgain(row)}>{d("ignoreRules.showAgain")}</BusyButton>}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>}
        {byHand && byHand.total > PAGE && <div className="mt-2 flex items-center gap-2 text-sm">
          <span className="text-muted-foreground">{d("count", { count: formatNumber(byHand.total) })}</span>
          <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>{t("discovery.previous")}</Button>
          <Button size="sm" variant="outline" disabled={offset + PAGE >= byHand.total} onClick={() => setOffset(offset + PAGE)}>{t("discovery.next")}</Button>
        </div>}
      </Section>
      {shown && <IgnoreRuleEditor key={shown.key} draft={shown.draft} onClose={close} onSaved={() => { close(); reload(); }} />}
    </div>
  );
}
