"use client";

import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { StateText } from "@/components/ui/facts";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { load } from "./loaded";

export type MissSettings = { misses: number; neighborDays: number; removeAfter: number | null };

/** The current values in one sentence (this block, and the summary line of Fleet -> Discovered) */
export function missSummary(t: (key: string, vars?: Record<string, string | number>) => string, s: MissSettings) {
  return t("discovery.misses.current", { misses: s.misses, days: s.neighborDays })
    + " " + (s.removeAfter ? t("discovery.misses.removeOn", { n: s.removeAfter }) : t("discovery.misses.removeOff"));
}

/**
 * Settings -> Discovery -> Devices no longer found: misses before "not seen recently" (subnet probe), days per missed
 * period (neighbor reports), and the optional removal after n misses (off by default, never AD rows). A row is never
 * removed because it was missed unless this is switched on; retention deletes rows not seen for its period anyway.
 */
export function MissSettingsBlock({ canEdit }: { canEdit: boolean }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.misses.${key}`, vars);
  const [settings, setSettings] = useState<MissSettings | null>(null);
  const [misses, setMisses] = useState("3");
  const [days, setDays] = useState("7");
  const [remove, setRemove] = useState(false);
  const [removeAfter, setRemoveAfter] = useState("10");
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const show = (s: MissSettings) => {
    setSettings(s);
    setMisses(String(s.misses));
    setDays(String(s.neighborDays));
    setRemove(s.removeAfter !== null);
    if (s.removeAfter !== null) setRemoveAfter(String(s.removeAfter));
  };
  useEffect(() => {
    let current = true;
    void load("/discovery/miss-settings", (r: MissSettings) => r).then((found) => {
      if (!current) return;
      if (found.data && typeof found.data.misses === "number") show(found.data);
      setError(found.error);
    });
    return () => { current = false; };
  }, []);

  const save = async () => {
    const result = await apiClient.request<MissSettings>("/discovery/miss-settings", {
      method: "PUT", showErrorToast: false, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ misses: Number(misses), neighborDays: Number(days), removeAfter: remove ? Number(removeAfter) : null }),
    });
    if (!result.ok || !result.data) { setError(result.error); setSaved(false); return; }
    show(result.data);
    setError(null);
    setSaved(true);
  };
  const edited = () => setSaved(false);

  return (
    <div className="space-y-4" data-testid="discovery-miss-settings">
      <p className="max-w-4xl text-sm text-muted-foreground">{d("note")}</p>
      {settings && <p className="text-sm" data-testid="discovery-miss-current">{missSummary(t, settings)}</p>}
      {settings && <div className="max-w-md space-y-3">
        <FormField label={d("missesField")} htmlFor="discovery-miss-count" help={d("missesHelp")}>
          <Input id="discovery-miss-count" type="number" min={1} max={100} value={misses} disabled={!canEdit}
            onChange={(e) => { setMisses(e.target.value); edited(); }} />
        </FormField>
        <FormField label={d("daysField")} htmlFor="discovery-miss-days" help={d("daysHelp")}>
          <Input id="discovery-miss-days" type="number" min={1} max={365} value={days} disabled={!canEdit}
            onChange={(e) => { setDays(e.target.value); edited(); }} />
        </FormField>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={remove} disabled={!canEdit} onChange={(e) => { setRemove(e.target.checked); edited(); }} />
          {d("removeField")}
        </label>
        {remove && <FormField label={d("removeAfterField")} htmlFor="discovery-remove-after" help={d("removeAfterHelp")}>
          <Input id="discovery-remove-after" type="number" min={1} max={1000} value={removeAfter} disabled={!canEdit}
            onChange={(e) => { setRemoveAfter(e.target.value); edited(); }} />
        </FormField>}
        {canEdit && <Button size="sm" onClick={() => void save()}>{d("save")}</Button>}
        {saved && <p role="status" className="text-sm"><StateText tone="good">{d("saved")}</StateText></p>}
      </div>}
      {error && <p role="alert" className="text-sm"><StateText tone="bad">{error}</StateText></p>}
    </div>
  );
}
