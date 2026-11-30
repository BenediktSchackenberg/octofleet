"use client";

import { Suspense } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Activity, List, Repeat } from "lucide-react";
import { StandardPage } from "@/components/ui/StandardPage";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { EventSearch } from "@/components/events/event-search";
import { RecurringEvents } from "@/components/events/recurring-events";
import { recurringFromParams, recurringToParams } from "@/lib/event-recurring";
import { useI18n } from "@/lib/i18n-context";

/**
 * The Events page: one list of all events - security events, the Windows event log and file audit
 * (EventSearch) - or the same events grouped as they recur over the fleet (RecurringEvents,
 * `?view=recurring`). Switching keeps the time range, the sources and the service logon setting.
 */
export default function EventsPage() {
  const { t } = useI18n();
  return (
    <StandardPage title={t("eventsPage.title")} description={t("eventsPage.description")}
      icon={<Activity className="h-6 w-6" aria-hidden="true" />}>
      <Suspense fallback={null}>
        <EventsViews />
      </Suspense>
    </StandardPage>
  );
}

function EventsViews() {
  const { t } = useI18n();
  const router = useRouter();
  const view = useSearchParams().get("view") === "recurring" ? "recurring" : "list";

  const switchTo = (next: string) => {
    if (next === view) return;
    const current = new URLSearchParams(window.location.search);
    if (next === "recurring") {
      router.replace(`/events?${recurringToParams(recurringFromParams(current))}`);
      return;
    }
    const f = recurringFromParams(current);
    const p = new URLSearchParams();
    if (current.get("range")) p.set("range", f.range);
    if (f.sources.length) p.set("source", f.sources.join(","));
    if (f.serviceLogons) p.set("service_logons", "1");
    router.replace(p.size ? `/events?${p}` : "/events");
  };

  return (
    <div className="space-y-4">
      <Tabs value={view} onValueChange={switchTo}>
        <TabsList variant="line" className="flex w-full justify-start gap-x-1 border-b p-0 group-data-[orientation=horizontal]/tabs:h-auto [&>[data-slot=tabs-trigger]]:flex-none">
          <TabsTrigger value="list" className="gap-2" data-testid="events-view-list">
            <List className="h-4 w-4" aria-hidden="true" />{t("eventsRecurring.views.list")}
          </TabsTrigger>
          <TabsTrigger value="recurring" className="gap-2" data-testid="events-view-recurring">
            <Repeat className="h-4 w-4" aria-hidden="true" />{t("eventsRecurring.views.recurring")}
          </TabsTrigger>
        </TabsList>
      </Tabs>
      {view === "recurring" ? <RecurringEvents /> : <EventSearch syncUrl />}
    </div>
  );
}
