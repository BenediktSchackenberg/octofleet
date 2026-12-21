"use client";

import { useEffect, useMemo, useState } from "react";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { BackToSettings } from "@/components/ui/BackToSettings";
import { PageHeader } from "@/components/ui/PageHeader";
import { SELECT_FIELD } from "@/components/ui/form-field";
import { SearchInput } from "@/components/ui/search-input";
import { EolOverridesBlock, type EolOverride } from "@/components/discovery/eol";
import { LOADING, load, type Loaded } from "@/components/discovery/loaded";

type Overrides = { overrides: EolOverride[]; products: string[] };

/** Settings -> Discovery -> End-of-life dates: the dates an admin set, with search and a product filter */
export default function DiscoveryEolPage() {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.eol.${key}`, vars);
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("discovery:manage");
  const [list, setList] = useState<Loaded<Overrides>>(LOADING);
  const [version, setVersion] = useState(0);
  const [search, setSearch] = useState("");
  const [product, setProduct] = useState("");
  useEffect(() => {
    let current = true;
    void load("/discovery/eol-overrides", (r: Overrides) => r).then((found) => { if (current) setList(found); });
    return () => { current = false; };
  }, [version]);
  const shown = useMemo<Loaded<Overrides>>(() => list.data ? { error: list.error, data: { ...list.data,
    overrides: list.data.overrides.filter((o) => (!product || o.product === product)
      && (!search || JSON.stringify(o).toLowerCase().includes(search.toLowerCase()))) } } : list, [list, search, product]);

  return (
    <div className="p-6 space-y-6">
      <div>
        <BackToSettings href="/settings/discovery" label={t("discovery.settingsTitle")} />
        <PageHeader title={d("overrides")} description={d("overridesNote")} />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <SearchInput value={search} onChange={setSearch} label={d("search")} className="w-72" testId="discovery-eol-search" />
        <select aria-label={d("product")} className={SELECT_FIELD} value={product} onChange={(e) => setProduct(e.target.value)}>
          <option value="">{d("anyProduct")}</option>
          {(list.data?.products ?? []).map((p) => <option key={p} value={p}>{p}</option>)}
        </select>
      </div>
      <EolOverridesBlock overrides={shown} canEdit={canEdit} onChanged={() => setVersion((v) => v + 1)} />
    </div>
  );
}
