"use client";

import { Activity } from "lucide-react";
import { StandardPage } from "@/components/ui/StandardPage";
import { EventSearch } from "@/components/events/event-search";
import { useI18n } from "@/lib/i18n-context";

/** One list of all events: security events, the Windows event log and file audit (see EventSearch) */
export default function EventsPage() {
  const { t } = useI18n();
  return (
    <StandardPage title={t("eventsPage.title")} description={t("eventsPage.description")}
      icon={<Activity className="h-6 w-6" aria-hidden="true" />}>
      <EventSearch syncUrl />
    </StandardPage>
  );
}
