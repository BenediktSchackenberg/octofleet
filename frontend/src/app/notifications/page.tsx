"use client";

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { Bell, Check, CheckCheck, Inbox, Mail } from "lucide-react";
import { ListPager } from "@/components/list-pager";
import { NoticeIcon, NoticeLink, RemoveNotice } from "@/components/notices";
import { BusyButton } from "@/components/ui/busy-button";
import { Button } from "@/components/ui/button";
import { StateText } from "@/components/ui/facts";
import { SELECT_FIELD } from "@/components/ui/form-field";
import { PageHeader } from "@/components/ui/PageHeader";
import { SearchInput } from "@/components/ui/search-input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { usePagedList } from "@/hooks/usePagedList";
import { useUrlText } from "@/hooks/useUrlText";
import { useAuth } from "@/lib/auth-context";
import { formatDateTime, formatNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { NOTICE_KINDS, NOTICE_PERMISSIONS, markAllRead, markRead, matchingNames, noticeText, noticeTitle, onBell, waitsForYou, type Notice } from "@/lib/notices";

/** `all` and `unread`: how many match the search and the kind, for the tabs; `waiting`: of the unread ones, what cannot be marked; `until`: what "all read" covers */
interface Answer { total: number; all: number; unread: number; waiting: number; until: string | null; notices: Notice[] }

export default function NotificationsPage() {
  return <Suspense fallback={null}><Notifications /></Suspense>;
}

/** What it is about, by its id: a renamed node or cluster keeps its link */
function About({ notice: n }: { notice: Notice }) {
  const [href, name] = n.kind === "cluster_run" ? [`/clusters/${n.data.clusterId}`, n.data.cluster]
    : n.kind === "alert" ? [n.data.nodeId && `/nodes/${n.data.nodeId}`, n.data.node] : [null, null];
  if (!name) return <span className="text-muted-foreground">-</span>;
  return href ? <Link href={href} className="hover:underline">{name}</Link> : name;
}

/** Everything the bell knows, also what is too old for it: searched, filtered and paged by the server */
function Notifications() {
  const { t, locale } = useI18n();
  const { hasPermission } = useAuth();
  const router = useRouter();
  const params = useSearchParams();
  const kinds = NOTICE_KINDS.filter((k) => hasPermission(NOTICE_PERMISSIONS[k]));
  const search = params.get("q") ?? "";
  const unread = params.get("show") === "unread";
  const kind = kinds.find((k) => k === params.get("kind")) ?? "";
  const setParam = (name: string, value: string) => {
    const next = new URLSearchParams(window.location.search);
    if (value) next.set(name, value); else next.delete(name);
    router.replace(`/notifications${next.size ? `?${next}` : ""}`, { scroll: false });
  };
  const query = useUrlText(search, (value) => setParam("q", value));
  const list = usePagedList<Answer>("/notices/all", { q: search, names: matchingNames(t, search), unread: unread ? "true" : null, kind });
  const { answer, reload } = list;
  // read or removed, here or in the bell, or something new came in
  useEffect(() => onBell(() => { void reload(); }), [reload]);
  const until = answer?.until;

  return (
    <div className="space-y-4 p-6">
      <PageHeader title={t("widgets.notifications.title")} description={t("notices.page.description")} icon={Bell} actions={<>
        {hasPermission("alerts:read") && <Button asChild size="sm" variant="outline"><Link href="/alerts">{t("notices.page.alerts")}</Link></Button>}
        {/* it marks everything: not offered next to a search or a kind, which show only a part */}
        {!search && !kind && <BusyButton size="sm" variant="outline" disabled={!until || !answer || answer.unread <= answer.waiting}
          onAction={() => until ? markAllRead(until) : undefined} icon={<CheckCheck aria-hidden="true" />} data-testid="notices-mark-all">
          {t("widgets.notifications.markAllRead")}</BusyButton>}
      </>} />
      <Tabs value={unread ? "unread" : "all"} onValueChange={(value) => setParam("show", value === "unread" ? value : "")}>
        <TabsList variant="line">
          <TabsTrigger value="all"><Inbox aria-hidden="true" />{t("notices.page.tabs.all")}{answer && ` (${formatNumber(answer.all)})`}</TabsTrigger>
          <TabsTrigger value="unread"><Mail aria-hidden="true" />{t("notices.page.tabs.unread")}{answer && ` (${formatNumber(answer.unread)})`}</TabsTrigger>
        </TabsList>
      </Tabs>
      <div className="flex flex-wrap items-center gap-2">
        <SearchInput {...query.field} label={t("notices.page.search")} className="max-w-sm" testId="notices-search" />
        {kinds.length > 1 && (
          <select className={SELECT_FIELD} value={kind} aria-label={t("notices.page.kind")} data-testid="notices-kind" onChange={(e) => setParam("kind", e.target.value)}>
            {["", ...kinds].map((k) => <option key={k} value={k}>{t(`notices.page.kinds.${k || "all"}`)}</option>)}
          </select>
        )}
      </div>
      {list.loading ? (
        <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
      ) : list.failed ? (
        <p role="alert" className="text-sm text-red-500">{t("notices.page.loadError")}</p>
      ) : !answer?.notices.length ? (
        <p className="border-t py-3 text-sm text-muted-foreground">{t(search || kind || unread ? "notices.page.noMatch" : "notices.page.empty")}</p>
      ) : (
        <div data-notices="" tabIndex={-1} className="outline-none">
          <Table data-testid="notices-table">
            <TableHeader>
              <TableRow>
                <TableHead>{t("notices.page.columns.notification")}</TableHead>
                <TableHead className="hidden md:table-cell">{t("notices.page.columns.about")}</TableHead>
                <TableHead className="hidden sm:table-cell">{t("notices.page.columns.time")}</TableHead>
                <TableHead><span className="sr-only">{t("notices.page.columns.actions")}</span></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {answer.notices.map((n) => {
                const text = noticeText(t, locale, n), title = noticeTitle(t, n), waits = waitsForYou(n);
                const read = t("notices.page.markRead", { title });
                return (
                  <TableRow key={n.id} className="[&>td]:align-top" data-testid="notice-row" data-read={n.read}>
                    <TableCell className="whitespace-normal wrap-anywhere">
                      <span className="flex items-start gap-3">
                        <span className={`mt-0.5 ${n.read ? "opacity-60" : ""}`}><NoticeIcon notice={n} /></span>
                        <span className="min-w-0">
                          <NoticeLink notice={n} className={`hover:underline ${n.read ? "text-muted-foreground" : "font-medium"}`}>
                            {!n.read && !waits && <span className="sr-only">{t("widgets.notifications.unread")}: </span>}{title}
                          </NoticeLink>
                          {text && <span className="block text-xs text-muted-foreground">{text}</span>}
                          <span className="block text-xs text-muted-foreground sm:hidden">{formatDateTime(n.at)}</span>
                        </span>
                      </span>
                    </TableCell>
                    <TableCell className="hidden md:table-cell"><About notice={n} /></TableCell>
                    <TableCell className="hidden text-muted-foreground sm:table-cell">{formatDateTime(n.at)}</TableCell>
                    <TableCell className="text-right">
                      {waits ? <StateText tone="warn">{t("notices.page.waits")}</StateText> : (
                        <span className="-my-1.5 inline-flex">
                          {!n.read && <BusyButton size="icon-sm" variant="ghost" className="text-muted-foreground hover:text-foreground" aria-label={read} title={read}
                            onAction={() => markRead(n)} icon={<Check aria-hidden="true" />} data-testid="notice-mark-read" />}
                          <RemoveNotice notice={n} />
                        </span>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
          <ListPager page={list.page} total={list.total} onPage={list.setPage} />
        </div>
      )}
    </div>
  );
}
