"use client";
/* eslint-disable react/jsx-key -- fact rows are [label, value] tuples, each value rendered once */

import {
  BarChart3, CheckCircle2, DollarSign, Download, Edit, FileText, Package, PieChart, Plus,
  Search, ShieldAlert, TestTube, Trash2, TrendingDown, Wand2, X, Zap, Loader2,
} from "lucide-react";
import {
  useMetering,
  formatCurrency, catName, catNodes, catLicenses, catCompliance,
  CATEGORIES, LICENSE_TYPES,
  type TrueUpEntry,
} from "@/hooks/useMetering";
import { formatLocalDate, formatNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";
import { FactGroup, FactGroups, Section } from "@/components/ui/facts";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { BusyButton } from "@/components/ui/busy-button";

type T = (key: string, vars?: Record<string, string | number>) => string;
const FIELD = "h-9 rounded-md border bg-background px-3 text-sm";

/** The licence state of an application as coloured text */
function ComplianceText({ status, t }: { status?: string; t: T }) {
  const s = status?.replace(/([A-Z])/g, "_$1").toLowerCase();
  switch (s) {
    case "compliant": return <span className="text-green-600 dark:text-green-500">{t("metering.state.compliant")}</span>;
    case "over_licensed": return <span className="text-blue-600 dark:text-blue-400">{t("metering.state.overLicensed")}</span>;
    case "under_licensed": return <span className="text-red-600 dark:text-red-500">{t("metering.state.underLicensed")}</span>;
    default: return <span className="text-muted-foreground">{t("metering.state.untracked")}</span>;
  }
}

/** A small headed list inside a section (title in the group-title style) */
function SubList({ title, empty, children }: { title: string; empty?: string | false; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <h3 className="mb-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">{title}</h3>
      {empty ? <p className="border-t py-1.5 text-sm text-muted-foreground">{empty}</p> : children}
    </div>
  );
}

export default function SoftwareMeteringPage() {
  const { t } = useI18n();
  const m = useMetering(t);
  const {
    activeTab, setActiveTab, loading, error, setError,
    dashboard, compliance,
    catalog, catalogSearch, setCatalogSearch, showCatalogForm, setShowCatalogForm,
    editingCatalog, setEditingCatalog, catalogForm, setCatalogForm, filteredCatalog,
    licenses, showLicenseForm, setShowLicenseForm, licenseForm, setLicenseForm,
    rules, showRuleForm, setShowRuleForm, ruleForm, setRuleForm, ruleTestResult, setRuleTestResult,
    reclaimCandidates, trueUp,
    saveCatalog, deleteCatalog, autoDiscover,
    saveLicense, deleteLicense,
    saveRule, testRule, deleteRule,
    exportTrueUpCsv, confirmDialog,
  } = m;

  const licenseType = (v: string) => LICENSE_TYPES.some((x) => x.value === v) ? t(`metering.licenseTypes.${v}`) : v;
  const category = (c: string) => CATEGORIES.includes(c) ? t(`metering.categories.${c}`) : c;
  const allCatalog = Array.isArray(catalog) ? catalog : [];
  const TABS = [
    { id: "dashboard", icon: BarChart3 }, { id: "catalog", icon: Package }, { id: "licenses", icon: FileText },
    { id: "rules", icon: Wand2 }, { id: "usage", icon: TrendingDown }, { id: "reports", icon: PieChart },
  ] as const;

  return (
    <div className="p-6 space-y-8">
      {confirmDialog}
      <PageHeader title={t("metering.title")} description={t("metering.description")} />

      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList variant="line">
          {TABS.map((tab) => (
            <TabsTrigger key={tab.id} value={tab.id}><tab.icon aria-hidden="true" />{t(`metering.tabs.${tab.id}`)}</TabsTrigger>
          ))}
        </TabsList>
      </Tabs>

      {error && (
        <p role="alert" className="flex items-center gap-2 text-sm text-red-500">
          {error}
          <button type="button" onClick={() => setError(null)} aria-label={t("widgets.close")} className="hover:text-red-400"><X className="h-4 w-4" /></button>
        </p>
      )}
      {loading && <p className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />{t("common.loading")}</p>}

      {/* ═══ Overview ═══ */}
      {activeTab === "dashboard" && (
        <div className="space-y-14">
          {compliance && (
            <Section title={t("metering.licencesTitle")} icon={ShieldAlert}>
              <FactGroups>
                <FactGroup title={t("metering.byState")} items={[
                  [t("metering.state.compliant"), <span className="text-green-600 dark:text-green-500">{formatNumber(compliance.compliant)}</span>],
                  [t("metering.state.overLicensed"), formatNumber(compliance.overLicensed ?? compliance.over_licensed ?? 0)],
                  [t("metering.state.underLicensed"), <span className={(compliance.underLicensed ?? compliance.under_licensed ?? 0) > 0 ? "text-red-600 dark:text-red-500" : ""}>{formatNumber(compliance.underLicensed ?? compliance.under_licensed ?? 0)}</span>],
                  [t("metering.state.untracked"), formatNumber(compliance.untracked)],
                ]} />
                <FactGroup title={t("metering.costs")} items={[
                  [t("metering.totalCost"), formatCurrency(compliance.totalCost ?? compliance.total_cost ?? 0)],
                  [t("metering.savings"), <span className="text-green-600 dark:text-green-500">{formatCurrency(compliance.potentialSavings ?? compliance.potential_savings ?? 0)}</span>],
                ]} />
              </FactGroups>
            </Section>
          )}

          {dashboard && (
            <Section title={t("metering.usageTitle")} icon={Package}>
              <div className="grid gap-x-10 gap-y-9 xl:grid-cols-2">
                <SubList title={t("metering.topInstalled")} empty={(dashboard.top_installed || []).length === 0 && t("metering.noSoftware")}>
                  <Table><TableBody>
                    {(dashboard.top_installed || []).slice(0, 10).map((s, i) => (
                      <TableRow key={i}>
                        <TableCell className="whitespace-normal">{s.name} <span className="text-muted-foreground">{s.publisher}</span></TableCell>
                        <TableCell className="text-right tabular-nums">{t("metering.nodes", { count: s.count || s.nodeCount || 0 })}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody></Table>
                </SubList>
                <SubList title={t("metering.costByCategory")} empty={(dashboard.cost_by_category || []).length === 0 && t("metering.noCosts")}>
                  <Table><TableBody>
                    {(dashboard.cost_by_category || []).map((c, i) => (
                      <TableRow key={i}><TableCell>{category(c.category)}</TableCell><TableCell className="text-right tabular-nums">{formatCurrency(c.cost)}</TableCell></TableRow>
                    ))}
                  </TableBody></Table>
                </SubList>
                <SubList title={t("metering.unused")} empty={(dashboard.top_unused || []).length === 0 && t("metering.noUsage")}>
                  <Table><TableBody>
                    {(dashboard.top_unused || []).slice(0, 8).map((s, i) => (
                      <TableRow key={i}>
                        <TableCell className="whitespace-normal">{s.name}</TableCell>
                        <TableCell className="text-right text-amber-600 tabular-nums dark:text-amber-500">{t("metering.daysUnused", { days: s.days_unused })}</TableCell>
                        <TableCell className="text-right tabular-nums text-muted-foreground">{t("metering.nodes", { count: s.node_count })}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody></Table>
                </SubList>
                <SubList title={t("metering.recentChanges")} empty={(dashboard.recent_changes || []).length === 0 && t("metering.noChanges")}>
                  <Table><TableBody>
                    {(dashboard.recent_changes || []).slice(0, 8).map((c, i) => (
                      <TableRow key={i}>
                        <TableCell><span className={c.change_type === "install" ? "text-green-600 dark:text-green-500" : "text-red-600 dark:text-red-500"}>
                          {c.change_type === "install" ? t("metering.installed") : c.change_type === "uninstall" ? t("metering.removed") : c.change_type}</span></TableCell>
                        <TableCell className="whitespace-normal">{c.name}</TableCell>
                        <TableCell className="text-muted-foreground">{c.node}</TableCell>
                        <TableCell className="text-right text-muted-foreground">{formatLocalDate(c.date)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody></Table>
                </SubList>
              </div>
            </Section>
          )}
        </div>
      )}

      {/* ═══ Catalog ═══ */}
      {activeTab === "catalog" && (
        <div className="space-y-6">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative w-full max-w-sm">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
              <input type="search" value={catalogSearch} onChange={(e) => setCatalogSearch(e.target.value)}
                placeholder={t("metering.searchCatalog")} aria-label={t("metering.searchCatalog")} className={`${FIELD} w-full pl-8`} />
            </div>
            <Button size="sm" variant="outline" className="h-9" onClick={autoDiscover} disabled={loading}><Zap aria-hidden="true" />{t("metering.autoDiscover")}</Button>
            <Button size="sm" variant="outline" className="h-9" onClick={() => { setShowCatalogForm(true); setEditingCatalog(null); setCatalogForm({ canonical_name: "", publisher: "", category: "Other", notes: "" }); }}>
              <Plus aria-hidden="true" />{t("metering.addEntry")}
            </Button>
          </div>

          {showCatalogForm && (
            <Section title={editingCatalog ? t("metering.editEntry") : t("metering.newEntry")}>
              <div className="grid max-w-4xl gap-3 sm:grid-cols-4">
                <label className="grid gap-1 text-sm">{t("metering.software")}<input className={FIELD} value={catalogForm.canonical_name} onChange={(e) => setCatalogForm({ ...catalogForm, canonical_name: e.target.value })} /></label>
                <label className="grid gap-1 text-sm">{t("metering.publisher")}<input className={FIELD} value={catalogForm.publisher} onChange={(e) => setCatalogForm({ ...catalogForm, publisher: e.target.value })} /></label>
                <label className="grid gap-1 text-sm">{t("metering.category")}
                  <select className={FIELD} value={catalogForm.category} onChange={(e) => setCatalogForm({ ...catalogForm, category: e.target.value })}>
                    {CATEGORIES.map((c) => <option key={c} value={c}>{category(c)}</option>)}
                  </select></label>
                <label className="grid gap-1 text-sm">{t("metering.notes")}<input className={FIELD} value={catalogForm.notes} onChange={(e) => setCatalogForm({ ...catalogForm, notes: e.target.value })} /></label>
              </div>
              <div className="mt-3 flex gap-2">
                <BusyButton size="sm" onAction={saveCatalog}>{t("common.save")}</BusyButton>
                <Button size="sm" variant="outline" onClick={() => setShowCatalogForm(false)}>{t("common.cancel")}</Button>
              </div>
            </Section>
          )}

          {filteredCatalog.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("metering.emptyCatalog")}</p>
          ) : (
            <Table>
              <TableHeader><TableRow>
                <TableHead>{t("metering.software")}</TableHead><TableHead>{t("metering.publisher")}</TableHead><TableHead>{t("metering.category")}</TableHead>
                <TableHead className="text-right">{t("metering.installedCol")}</TableHead><TableHead className="text-right">{t("metering.licensedCol")}</TableHead>
                <TableHead>{t("metering.compliance")}</TableHead><TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {filteredCatalog.map((c) => (
                  <TableRow key={c.id}>
                    <TableCell className="font-medium">{catName(c)}</TableCell>
                    <TableCell className="text-muted-foreground">{c.publisher || "-"}</TableCell>
                    <TableCell>{category(c.category)}</TableCell>
                    <TableCell className="text-right tabular-nums">{catNodes(c) ?? "-"}</TableCell>
                    <TableCell className="text-right tabular-nums">{catLicenses(c) ?? "-"}</TableCell>
                    <TableCell><ComplianceText status={catCompliance(c)} t={t} /></TableCell>
                    <TableCell className="text-right">
                      <Button size="sm" variant="ghost" aria-label={t("metering.editNamed", { name: catName(c) })} onClick={() => { setEditingCatalog(c); setCatalogForm({ canonical_name: catName(c), publisher: c.publisher || "", category: c.category, notes: c.notes || "" }); setShowCatalogForm(true); }}><Edit aria-hidden="true" /></Button>
                      <BusyButton size="sm" variant="ghost" className="text-red-600 dark:text-red-500" aria-label={t("metering.deleteNamed", { name: catName(c) })} onAction={() => deleteCatalog(c.id, catName(c))}><Trash2 aria-hidden="true" /></BusyButton>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </div>
      )}

      {/* ═══ Licences ═══ */}
      {activeTab === "licenses" && (
        <div className="space-y-6">
          <div><Button size="sm" variant="outline" onClick={() => setShowLicenseForm(true)}><Plus aria-hidden="true" />{t("metering.addLicense")}</Button></div>
          {showLicenseForm && (
            <Section title={t("metering.newLicense")}>
              <div className="grid max-w-4xl gap-3 sm:grid-cols-3">
                <label className="grid gap-1 text-sm">{t("metering.software")}
                  <select className={FIELD} value={licenseForm.catalog_id} onChange={(e) => setLicenseForm({ ...licenseForm, catalog_id: e.target.value })}>
                    <option value="">{t("metering.chooseSoftware")}</option>
                    {allCatalog.map((c) => <option key={c.id} value={c.id}>{catName(c)}</option>)}
                  </select></label>
                <label className="grid gap-1 text-sm">{t("metering.type")}
                  <select className={FIELD} value={licenseForm.license_type} onChange={(e) => setLicenseForm({ ...licenseForm, license_type: e.target.value })}>
                    {LICENSE_TYPES.map((x) => <option key={x.value} value={x.value}>{licenseType(x.value)}</option>)}
                  </select></label>
                <label className="grid gap-1 text-sm">{t("metering.totalLicenses")}<input type="number" min={0} className={FIELD} value={licenseForm.total_licenses} onChange={(e) => setLicenseForm({ ...licenseForm, total_licenses: e.target.value })} /></label>
                <label className="grid gap-1 text-sm">{t("metering.costPerLicense")}<input type="number" min={0} step="0.01" className={FIELD} value={licenseForm.cost_per_license} onChange={(e) => setLicenseForm({ ...licenseForm, cost_per_license: e.target.value })} /></label>
                <label className="grid gap-1 text-sm">{t("metering.vendor")}<input className={FIELD} value={licenseForm.vendor} onChange={(e) => setLicenseForm({ ...licenseForm, vendor: e.target.value })} /></label>
                <label className="grid gap-1 text-sm">{t("metering.contract")}<input className={FIELD} value={licenseForm.contract_id} onChange={(e) => setLicenseForm({ ...licenseForm, contract_id: e.target.value })} /></label>
                <label className="grid gap-1 text-sm">{t("metering.expires")}<input type="date" className={FIELD} value={licenseForm.expires_at} onChange={(e) => setLicenseForm({ ...licenseForm, expires_at: e.target.value })} /></label>
                <label className="grid gap-1 text-sm sm:col-span-2">{t("metering.notes")}<input className={FIELD} value={licenseForm.notes} onChange={(e) => setLicenseForm({ ...licenseForm, notes: e.target.value })} /></label>
              </div>
              <div className="mt-3 flex gap-2">
                <BusyButton size="sm" onAction={saveLicense}>{t("common.save")}</BusyButton>
                <Button size="sm" variant="outline" onClick={() => setShowLicenseForm(false)}>{t("common.cancel")}</Button>
              </div>
            </Section>
          )}
          {licenses.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("metering.emptyLicenses")}</p>
          ) : (
            <Table>
              <TableHeader><TableRow>
                <TableHead>{t("metering.software")}</TableHead><TableHead>{t("metering.type")}</TableHead>
                <TableHead className="text-right">{t("metering.licensesCol")}</TableHead><TableHead className="text-right">{t("metering.installedCol")}</TableHead>
                <TableHead className="text-right">{t("metering.costCol")}</TableHead><TableHead>{t("metering.vendor")}</TableHead><TableHead>{t("metering.expires")}</TableHead>
                <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {licenses.map((l) => (
                  <TableRow key={l.id}>
                    <TableCell>{l.catalog_name || l.catalog_id}</TableCell>
                    <TableCell>{licenseType(l.license_type)}</TableCell>
                    <TableCell className="text-right tabular-nums">{l.total_licenses ?? "∞"}</TableCell>
                    <TableCell className="text-right tabular-nums">{l.installed_count ?? "-"}</TableCell>
                    <TableCell className="text-right tabular-nums">{formatCurrency(l.cost_per_license, l.currency)}</TableCell>
                    <TableCell className="text-muted-foreground">{l.vendor || "-"}</TableCell>
                    <TableCell className="text-muted-foreground">{l.expires_at ? formatLocalDate(l.expires_at) : "-"}</TableCell>
                    <TableCell className="text-right">
                      <BusyButton size="sm" variant="ghost" className="text-red-600 dark:text-red-500" aria-label={t("metering.deleteNamed", { name: l.catalog_name || String(l.catalog_id) })} onAction={() => deleteLicense(l.id, l.catalog_name || String(l.catalog_id))}><Trash2 aria-hidden="true" /></BusyButton>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </div>
      )}

      {/* ═══ Normalisation rules ═══ */}
      {activeTab === "rules" && (
        <div className="space-y-6">
          <p className="text-sm text-muted-foreground">{t("metering.rulesHint")}</p>
          <div><Button size="sm" variant="outline" onClick={() => setShowRuleForm(true)}><Plus aria-hidden="true" />{t("metering.addRule")}</Button></div>
          {showRuleForm && (
            <Section title={t("metering.newRule")}>
              <div className="grid max-w-4xl gap-3 sm:grid-cols-4">
                <label className="grid gap-1 text-sm">{t("metering.pattern")}<input className={FIELD} placeholder="%Chrome%" value={ruleForm.pattern} onChange={(e) => setRuleForm({ ...ruleForm, pattern: e.target.value })} /></label>{/* i18n-ignore */}
                <label className="grid gap-1 text-sm">{t("metering.matchType")}
                  <select className={FIELD} value={ruleForm.match_type} onChange={(e) => setRuleForm({ ...ruleForm, match_type: e.target.value })}>
                    <option value="like">{t("metering.match.like")}</option>
                    <option value="regex">{t("metering.match.regex")}</option>
                    <option value="exact">{t("metering.match.exact")}</option>
                  </select></label>
                <label className="grid gap-1 text-sm">{t("metering.mapsTo")}
                  <select className={FIELD} value={ruleForm.catalog_id} onChange={(e) => setRuleForm({ ...ruleForm, catalog_id: e.target.value })}>
                    <option value="">{t("metering.chooseSoftware")}</option>
                    {allCatalog.map((c) => <option key={c.id} value={c.id}>{catName(c)}</option>)}
                  </select></label>
                <label className="grid gap-1 text-sm">{t("metering.priority")}<input type="number" className={FIELD} value={ruleForm.priority} onChange={(e) => setRuleForm({ ...ruleForm, priority: e.target.value })} /></label>
              </div>
              <div className="mt-3 flex gap-2">
                <BusyButton size="sm" onAction={saveRule}>{t("common.save")}</BusyButton>
                <BusyButton size="sm" variant="outline" onAction={testRule}><TestTube aria-hidden="true" />{t("metering.test")}</BusyButton>
                <Button size="sm" variant="outline" onClick={() => { setShowRuleForm(false); setRuleTestResult(null); }}>{t("common.cancel")}</Button>
              </div>
              {ruleTestResult && (
                <div className="mt-4">
                  <h3 className="mb-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">{t("metering.matches", { count: ruleTestResult.length })}</h3>
                  {ruleTestResult.length === 0
                    ? <p className="text-sm text-muted-foreground">{t("metering.noMatches")}</p>
                    : <ul className="max-h-40 overflow-y-auto border-t font-mono text-xs">{ruleTestResult.map((x, i) => <li key={i} className="border-b py-1">{x}</li>)}</ul>}
                </div>
              )}
            </Section>
          )}
          {rules.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("metering.emptyRules")}</p>
          ) : (
            <Table>
              <TableHeader><TableRow>
                <TableHead>{t("metering.pattern")}</TableHead><TableHead>{t("metering.matchType")}</TableHead><TableHead>{t("metering.mapsTo")}</TableHead>
                <TableHead className="text-right">{t("metering.priority")}</TableHead><TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {rules.map((r) => (
                  <TableRow key={r.id}>
                    <TableCell className="font-mono">{r.pattern}</TableCell>
                    <TableCell>{["like", "regex", "exact"].includes(r.match_type) ? t(`metering.match.${r.match_type}`) : r.match_type}</TableCell>
                    <TableCell>{r.catalog_name || r.catalog_id}</TableCell>
                    <TableCell className="text-right tabular-nums">{r.priority}</TableCell>
                    <TableCell className="text-right">
                      <BusyButton size="sm" variant="ghost" className="text-red-600 dark:text-red-500" aria-label={t("metering.deleteNamed", { name: r.pattern })} onAction={() => deleteRule(r.id)}><Trash2 aria-hidden="true" /></BusyButton>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </div>
      )}

      {/* ═══ Reclamation ═══ */}
      {activeTab === "usage" && (
        <div className="space-y-6">
          <p className="text-sm text-muted-foreground">{t("metering.reclaimHint")}</p>
          {reclaimCandidates.length === 0 ? (
            <p className="flex items-center gap-2 text-sm text-muted-foreground"><CheckCircle2 className="h-4 w-4 text-green-500" aria-hidden="true" />{t("metering.noReclaim")}</p>
          ) : (
            <Table>
              <TableHeader><TableRow>
                <TableHead>{t("metering.software")}</TableHead><TableHead>{t("metering.node")}</TableHead>
                <TableHead className="text-right">{t("metering.daysUnusedCol")}</TableHead><TableHead className="text-right">{t("metering.licenseCost")}</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {reclaimCandidates.map((r, i) => (
                  <TableRow key={i}>
                    <TableCell>{r.catalog_name || r.software_name}</TableCell>
                    <TableCell className="text-muted-foreground">{r.node_hostname}</TableCell>
                    <TableCell className="text-right tabular-nums text-amber-600 dark:text-amber-500">{r.days_unused}</TableCell>
                    <TableCell className="text-right tabular-nums">{formatCurrency(r.license_cost)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </div>
      )}

      {/* ═══ True-up ═══ */}
      {activeTab === "reports" && (
        <Section title={t("metering.trueUp")} icon={DollarSign}
          action={<BusyButton size="sm" variant="outline" onAction={exportTrueUpCsv}><Download aria-hidden="true" />{t("metering.exportCsv")}</BusyButton>}>
          {(!trueUp || trueUp.length === 0) ? (
            <p className="text-sm text-muted-foreground">{t("metering.emptyTrueUp")}</p>
          ) : (
            <Table>
              <TableHeader><TableRow>
                <TableHead>{t("metering.software")}</TableHead><TableHead className="text-right">{t("metering.purchased")}</TableHead>
                <TableHead className="text-right">{t("metering.installedCol")}</TableHead><TableHead className="text-right">{t("metering.used")}</TableHead>
                <TableHead>{t("metering.compliance")}</TableHead><TableHead className="text-right">{t("metering.totalCost")}</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {(trueUp || []).map((r: TrueUpEntry, i: number) => (
                  <TableRow key={i}>
                    <TableCell className="font-medium">{r.name}</TableCell>
                    <TableCell className="text-right tabular-nums">{r.purchased ?? "∞"}</TableCell>
                    <TableCell className="text-right tabular-nums">{r.installed}</TableCell>
                    <TableCell className="text-right tabular-nums">{r.used ?? "-"}</TableCell>
                    <TableCell><ComplianceText status={r.status} t={t} /></TableCell>
                    <TableCell className="text-right tabular-nums">{formatCurrency(r.total_cost)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </Section>
      )}
    </div>
  );
}
