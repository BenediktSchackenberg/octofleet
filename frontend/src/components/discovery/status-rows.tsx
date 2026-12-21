"use client";

import { useEffect, useState } from "react";
import { useI18n } from "@/lib/i18n-context";
import { MethodStatusBlock, type MethodStatus } from "./method-status";
import { LOADING, load, type Loaded } from "./loaded";
import { SettingsCard } from "./settings-layout";
import { Activity } from "lucide-react";

/** The method statuses of one sub-page (the methods `pick` selects), as a card: last run, short result, last error */
export function StatusCard({ pick, version = 0, testId }: { pick: (method: string) => boolean; version?: number; testId?: string }) {
  const { t } = useI18n();
  const [status, setStatus] = useState<Loaded<MethodStatus[]>>(LOADING);
  useEffect(() => {
    let current = true;
    void load("/discovery/status", (r: { methods: MethodStatus[] }) => r.methods.filter((m) => pick(m.method)))
      .then((found) => { if (current) setStatus(found); });
    return () => { current = false; };
    // pick is a constant of the page
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [version]);
  return (
    <SettingsCard title={t("discovered.status.title")} icon={Activity} testId={testId ?? "discovery-method-status"}>
      <MethodStatusBlock list={status} />
    </SettingsCard>
  );
}
