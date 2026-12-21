"use client";

import { useEffect, useMemo, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { Clock } from "lucide-react";
import { MissSettingsBlock } from "@/components/discovery/miss-settings-block";
import { SettingsCard } from "@/components/discovery/settings-layout";
import { BackToSettings } from "@/components/ui/BackToSettings";
import { PageHeader } from "@/components/ui/PageHeader";
import { StateText } from "@/components/ui/facts";
import { SELECT_FIELD } from "@/components/ui/form-field";
import { SearchInput } from "@/components/ui/search-input";
import { Button } from "@/components/ui/button";
import { load } from "@/components/discovery/loaded";
import { RuleEditor, RuleGroups, type Draft, type RuleDevice, type Rules } from "@/components/discovery/rules-block";
import { countKey } from "@/lib/plural";

type DeviceRow = { id: string; fqdn: string | null; hostname: string | null; ip: string | null; kind: string | null;
  classification: { evidence: { type: string; value: string }[] } | null };

/**
 * Settings -> Discovery -> Classification rules: every rule, grouped by evidence type (foldable), with search and
 * filters. "Add rule" and a rule's Edit/View open the side panel. Fleet -> Discovered links here with a row's
 * evidence (?add=1&row=<uuid>&ruleEvidence=&ruleValue=): the panel opens with it, the device on top.
 */
export default function DiscoveryRulesPage() {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("discovery:manage");
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [rules, setRules] = useState<Rules | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const [device, setDevice] = useState<RuleDevice | null>(null);
  const [panel, setPanel] = useState<{ draft: Draft; key: number } | null>(null);
  const [search, setSearch] = useState("");
  const [origin, setOrigin] = useState("");
  const [kind, setKind] = useState("");
  const [state, setState] = useState("");

  const rowId = params.get("row");
  const fromRow = params.get("add") === "1";
  useEffect(() => {
    let current = true;
    void load("/discovery/rules", (r: Rules) => r).then((found) => {
      if (!current) return;
      setRules(found.data);
      setError(found.error);
    });
    return () => { current = false; };
  }, [version]);
  useEffect(() => {
    if (!rowId) return;
    let current = true;
    void load(`/discovered?view=all&row=${encodeURIComponent(rowId)}`, (r: { rows: DeviceRow[] }) => r.rows[0] ?? null).then((found) => {
      const row = found.data;
      if (current && row) setDevice({ id: row.id, name: row.fqdn || row.hostname || row.ip || row.id, kind: row.kind,
        evidence: row.classification?.evidence?.slice(0, 6) ?? [] });
    });
    return () => { current = false; };
  }, [rowId]);

  const shown = panel ?? (fromRow ? { draft: { evidence: params.get("ruleEvidence") ?? undefined,
    sample: params.get("ruleValue") ?? undefined }, key: 0 } : null);
  const close = () => {
    setPanel(null);
    if (fromRow) router.replace(pathname, { scroll: false });
  };
  const visible = useMemo(() => (rules?.rules ?? []).filter((rule) => {
    const text = `${rule.name} ${rule.pattern} ${rule.osName ?? ""}`.toLowerCase();
    return (!search || text.includes(search.toLowerCase())) && (!origin || rule.origin === origin) && (!kind || rule.kind === kind)
      && (!state || (state === "on") === rule.enabled);
  }), [rules, search, origin, kind, state]);

  return (
    <div className="p-6 space-y-6">
      <div>
        <BackToSettings href="/settings/discovery" label={t("discovery.settingsTitle")} />
        <PageHeader title={d("rules.title")} description={d("rules.note")}
          actions={canEdit ? <Button size="sm" onClick={() => setPanel({ draft: {}, key: Date.now() })}>{d("rules.add")}</Button> : undefined} />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <SearchInput value={search} onChange={setSearch} label={d("rules.search")} className="w-72" testId="discovery-rules-search" />
        <select aria-label={d("rules.origin")} className={SELECT_FIELD} value={origin} onChange={(e) => setOrigin(e.target.value)}>
          <option value="">{d("rules.anyOrigin")}</option>
          <option value="admin">{d("rules.admin")}</option>
          <option value="shipped">{d("rules.shipped")}</option>
        </select>
        <select aria-label={d("kind")} className={SELECT_FIELD} value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">{d("allKinds")}</option>
          {(rules?.kinds ?? []).map((k) => <option key={k} value={k}>{d(`kinds.${k}`)}</option>)}
        </select>
        <select aria-label={d("rules.state")} className={SELECT_FIELD} value={state} onChange={(e) => setState(e.target.value)}>
          <option value="">{d("rules.anyState")}</option>
          <option value="on">{d("rules.on")}</option>
          <option value="off">{d("rules.off")}</option>
        </select>
        <span className="text-sm text-muted-foreground" data-testid="discovery-rules-count">
          {d(countKey("rules.shown", rules?.rules.length ?? 0), { n: visible.length, total: rules?.rules.length ?? 0 })}</span>
      </div>
      {error && <p role="alert" className="text-sm"><StateText tone="bad">{error}</StateText></p>}
      {!rules && !error && <p className="text-sm text-muted-foreground">{t("common.loading")}</p>}
      {rules && <RuleGroups rules={visible} canEdit={canEdit} search={search || origin || kind || state}
        onOpen={(rule) => setPanel({ draft: { rule }, key: Date.now() })} onChanged={() => setVersion((v) => v + 1)} />}
      {rules && shown && <RuleEditor key={shown.key} open draft={shown.draft} device={fromRow && !panel ? device : null}
        kinds={rules.kinds} types={rules.evidence} canEdit={canEdit} onClose={close}
        onSaved={() => { close(); setVersion((v) => v + 1); }} />}
      {/* "Devices no longer found" applies to probe and neighbor rows alike: one setting, here with the other rules */}
      <SettingsCard id="discovery-misses" title={t("discovery.misses.title")} icon={Clock} testId="discovery-misses">
        <MissSettingsBlock canEdit={canEdit} />
      </SettingsCard>
    </div>
  );
}
