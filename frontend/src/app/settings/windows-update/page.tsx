"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { toast } from "sonner";
import { AuValue, auPlanText, type AuNode, type AuPlan } from "@/components/au-options";
import { ListPager, ListSearch, PAGE_SIZE } from "@/components/list-pager";
import { BackToSettings } from "@/components/ui/BackToSettings";
import { BusyButton } from "@/components/ui/busy-button";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { StateText } from "@/components/ui/facts";
import { PageHeader } from "@/components/ui/PageHeader";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { formatDateTime, formatNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";

interface Row extends AuNode { id: string; hostname: string; os: string | null; online: boolean }
interface View {
  fleet: { on: boolean; by: string | null; at: string | null };
  counts: Record<AuPlan, { count: number; clusterNodes: number }>;
  total: number;
  items: Row[];
}

const PLANS: AuPlan[] = ["change", "policy", "agent_too_old", "left_out", "os_too_old", "not_read", "right"];

/** Settings -> Windows Update on servers (AUOptions 7): the switch, the servers it changes before anyone turns it on,
 *  and the servers it leaves as they are with the reason. The tab, the search and the page are in the URL. */
export default function WindowsUpdateOnServersPage() {
  const { t } = useI18n();
  const { isAdmin } = useAuth();
  const { confirm, dialog } = useConfirm();
  const params = useSearchParams();
  const wanted = params.get("plan") as AuPlan | null;
  const plan: AuPlan = wanted && PLANS.includes(wanted) ? wanted : "change";
  const search = params.get("search") ?? "";
  const page = Math.max(0, Number.parseInt(params.get("page") ?? "0", 10) || 0);
  const [text, setText] = useState(search);
  const [view, setView] = useState<View | null>(null);
  const [failed, setFailed] = useState(false);
  const [reload, setReload] = useState(0);

  // changed from the address as it is now, at once: a page navigation is built from what was last shown, so a search typed
  // right after a click on a tab took the tab back (or the tab the search)
  const go = useCallback((next: { plan?: AuPlan; search?: string; page?: number }) => {
    const url = new URL(window.location.href);
    const set = (key: string, value: string) => { if (value) url.searchParams.set(key, value); else url.searchParams.delete(key); };
    if (next.plan !== undefined) set("plan", next.plan === "change" ? "" : next.plan);
    if (next.search !== undefined) set("search", next.search);
    set("page", next.page ? String(next.page) : "");
    // null: with its own state Next.js takes the change for its own and does not tell useSearchParams
    window.history.replaceState(null, "", url.pathname + url.search);
  }, []);

  useEffect(() => {
    if (text === search) return;
    const timer = setTimeout(() => go({ search: text }), 300);
    return () => clearTimeout(timer);
  }, [text, search, go]);

  useEffect(() => {
    let alive = true;
    const q = new URLSearchParams({ plan, limit: String(PAGE_SIZE), offset: String(page * PAGE_SIZE) });
    if (search) q.set("search", search);
    apiClient.get<View>(`/patches/au-options?${q}`, { showErrorToast: false })
      .then((res) => { if (alive) { setView(res ?? null); setFailed(!res); } }).catch(() => { if (alive) setFailed(true); });
    return () => { alive = false; };
  }, [plan, search, page, reload]);

  const change = view?.counts.change;
  const turn = async () => {
    if (!view || !change) return;
    const on = !view.fleet.on;
    const yes = await confirm(on ? {
      title: t("auOptions.confirmOn", { count: change.count }), confirmLabel: t("auOptions.turnOn"), testId: "au-options-confirm",
      body: <><p>{t("auOptions.confirmOnBody")}</p><p>{t("auOptions.confirmNoAutoUpdate")}</p>{change.clusterNodes > 0 && <p>{t("auOptions.confirmCluster", { count: change.clusterNodes })}</p>}</>,
    } : { title: t("auOptions.confirmOff"), body: t("auOptions.confirmOffBody"), confirmLabel: t("auOptions.turnOff"), testId: "au-options-confirm" });
    if (!yes) return;
    const res = await apiClient.request<{ fleet: View["fleet"] }>("/patches/au-options", {
      method: "PUT", headers: { "Content-Type": "application/json" }, showErrorToast: false,
      body: JSON.stringify(on ? { on, expected: change.count } : { on }),
    });
    if (res.ok) toast.success(t(on ? "auOptions.isOn" : "auOptions.isOff"));
    else toast.error(t(res.status === 409 ? "auOptions.previewChanged" : "auOptions.notSaved"), { description: res.status === 409 ? undefined : res.error ?? undefined });
    setReload((n) => n + 1);
  };

  return (
    <div className="space-y-6 p-6">
      {dialog}
      <div>
        <BackToSettings />
        <PageHeader title={t("auOptions.title")} description={t("auOptions.description")} />
      </div>
      {failed && !view ? <p className="text-sm text-red-500">{t("auOptions.notLoaded")}</p>
        : !view ? <p className="text-sm text-muted-foreground">{t("common.loading")}</p> : (
        <>
          <div className="space-y-1 text-sm" data-testid="au-options-fleet" data-on={view.fleet.on}>
            <div className="flex flex-wrap items-center gap-3">
              <StateText tone={view.fleet.on ? "good" : "warn"}>{t(view.fleet.on ? "auOptions.fleetOn" : "auOptions.fleetOff")}</StateText>
              {isAdmin() && (
                <BusyButton size="sm" variant={view.fleet.on ? "outline" : "default"} onAction={turn} data-testid="au-options-turn">
                  {t(view.fleet.on ? "auOptions.turnOff" : "auOptions.turnOn")}
                </BusyButton>
              )}
              {view.fleet.by && view.fleet.at && <span className="text-muted-foreground">{t("auOptions.changedBy", { user: view.fleet.by, time: formatDateTime(view.fleet.at) })}</span>}
            </div>
            <p className="max-w-3xl text-muted-foreground">{t("auOptions.hint")}</p>
          </div>
          <div className="space-y-3">
            <Tabs value={plan} onValueChange={(v) => go({ plan: v as AuPlan })}>
              <TabsList variant="line" aria-label={t("auOptions.tabsLabel")} className="flex-wrap">
                {PLANS.map((p) => (
                  <TabsTrigger key={p} value={p} data-testid={`au-options-tab-${p}`}>{t(`auOptions.tab.${p}`)} ({formatNumber(view.counts[p].count)})</TabsTrigger>
                ))}
              </TabsList>
            </Tabs>
            <ListSearch value={text} onChange={setText} label={t("auOptions.search")} />
            {view.items.length === 0 ? <p className="text-sm text-muted-foreground">{t("auOptions.empty")}</p> : (
              <Table>
                <TableHeader><TableRow>
                  <TableHead>{t("auOptions.server")}</TableHead><TableHead>{t("auOptions.now")}</TableHead><TableHead>{t("auOptions.whatHappens")}</TableHead>
                </TableRow></TableHeader>
                <TableBody>
                  {view.items.map((row) => (
                    <TableRow key={row.id} className="align-top" data-testid={`au-options-row-${row.hostname}`}>
                      <TableCell className="whitespace-normal wrap-anywhere">
                        <Link href={`/nodes/${row.id}?tab=updates`} className="font-medium text-primary hover:underline">{row.hostname}</Link>
                        <div className="text-xs text-muted-foreground">{row.os}{row.clusterNode && <> · <StateText tone={row.plan === "right" ? undefined : "bad"}>{t("auOptions.clusterNode")}</StateText></>}</div>
                      </TableCell>
                      <TableCell className="whitespace-normal"><AuValue node={row} /></TableCell>
                      <TableCell className="whitespace-normal">{row.plan === "right" ? "-" : auPlanText(t, row, view.fleet.on)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
            <ListPager page={page} total={view.total} onPage={(p) => go({ page: p })} />
          </div>
        </>
      )}
    </div>
  );
}
