"use client";

import { useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { StateText } from "@/components/ui/facts";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { SUBHEADING } from "./accounts-block";
import { EXAMPLES } from "./examples";

export type ProbeWindow = { start: string; end: string; days: number[]; timezone: string };
export type ProbeSettings = { enabled: boolean; rate: number; concurrency: number; maxRunMinutes: number; exclude: string[];
  window: ProbeWindow | null; inWindow: boolean; maxAddresses: number };

const DAYS = [1, 2, 3, 4, 5, 6, 7];

/**
 * Settings -> Discovery -> Active subnet probe -> Limits and schedule: new targets a second, connections at once,
 * the max run time, the exclude list (never probed), and the window in which probes may run.
 */
export function ProbeSettingsBlock({ settings, canEdit, onChanged }: {
  settings: ProbeSettings | null; canEdit: boolean; onChanged: () => void | Promise<void>;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.probe.${key}`, vars);
  const [rate, setRate] = useState(10);
  const [concurrency, setConcurrency] = useState(20);
  const [maxRun, setMaxRun] = useState(240);
  const [exclude, setExclude] = useState("");
  const [useWindow, setUseWindow] = useState(false);
  const [window, setWindow] = useState<ProbeWindow>({ start: "22:00", end: "05:00", days: [1, 2, 3, 4, 5], timezone: "UTC" });
  const [error, setError] = useState<string | null>(null);
  // the form starts from what is stored, and again when that changes (a save) - not on every reload of the page's
  // lists (Cancel, Resume, a new probe), which would throw away what is being typed. Set while rendering (React's
  // "adjusting state when a prop changes"), no effect.
  const stored = settings ? JSON.stringify([settings.rate, settings.concurrency, settings.maxRunMinutes, settings.exclude, settings.window]) : "";
  const [shown, setShown] = useState("");
  if (settings && stored !== shown) {
    setShown(stored);
    setRate(settings.rate ?? 10); setConcurrency(settings.concurrency ?? 20); setMaxRun(settings.maxRunMinutes ?? 240);
    setExclude((settings.exclude ?? []).join("\n")); setUseWindow(Boolean(settings.window));
    if (settings.window) setWindow(settings.window);
  }
  if (!settings) return null;

  const save = async () => {
    const result = await apiClient.request("/discovery/probes/settings", {
      method: "PUT", showErrorToast: false, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: settings.enabled, rate, concurrency, maxRunMinutes: maxRun,
        exclude: exclude.split(/[\s,]+/).filter(Boolean), window: useWindow ? window : null }) });
    if (!result.ok) { setError(result.error); return; }
    setError(null);
    await onChanged();
  };
  const seconds = Math.ceil((settings.maxAddresses ?? 65536) / Math.max(1, rate));

  return (
    <div className="space-y-4" data-testid="discovery-probe-settings">
      <h3 className={SUBHEADING}>{d("title")}</h3>
      <p className="max-w-4xl text-sm text-muted-foreground">{d("note")}</p>
      <div className="flex flex-wrap items-start gap-4">
        <FormField label={d("rate")} htmlFor="probe-rate" help={d("rateHelp", { minutes: Math.ceil(seconds / 60) })} className="w-56">
          <Input id="probe-rate" type="number" min={1} max={2000} disabled={!canEdit} value={rate} onChange={(e) => setRate(Number(e.target.value) || 1)} />
        </FormField>
        <FormField label={d("concurrency")} htmlFor="probe-concurrency" help={d("concurrencyHelp")} className="w-56">
          <Input id="probe-concurrency" type="number" min={1} max={2000} disabled={!canEdit} value={concurrency}
            onChange={(e) => setConcurrency(Number(e.target.value) || 1)} />
        </FormField>
        <FormField label={d("maxRun")} htmlFor="probe-max-run" help={d("maxRunHelp")} className="w-56">
          <Input id="probe-max-run" type="number" min={1} max={10080} disabled={!canEdit} value={maxRun} onChange={(e) => setMaxRun(Number(e.target.value) || 1)} />
        </FormField>
      </div>
      <FormField label={d("exclude")} htmlFor="probe-exclude" help={d("excludeHelp")} className="max-w-xl">
        <textarea id="probe-exclude" rows={3} disabled={!canEdit} value={exclude} placeholder={EXAMPLES.probeExclude}
          className="w-full rounded-md border bg-background px-3 py-2 font-mono text-sm" onChange={(e) => setExclude(e.target.value)} />
      </FormField>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" disabled={!canEdit} checked={useWindow} onChange={(e) => setUseWindow(e.target.checked)} />{d("useWindow")}
      </label>
      {useWindow && (
        <div className="flex flex-wrap items-start gap-4" data-testid="discovery-probe-window">
          <FormField label={d("from")} htmlFor="probe-window-start" className="w-32">
            <Input id="probe-window-start" type="time" disabled={!canEdit} value={window.start} onChange={(e) => setWindow({ ...window, start: e.target.value })} />
          </FormField>
          <FormField label={d("to")} htmlFor="probe-window-end" className="w-32">
            <Input id="probe-window-end" type="time" disabled={!canEdit} value={window.end} onChange={(e) => setWindow({ ...window, end: e.target.value })} />
          </FormField>
          <FormField label={d("timezone")} htmlFor="probe-window-tz" className="w-56">
            <Input id="probe-window-tz" disabled={!canEdit} value={window.timezone} placeholder={EXAMPLES.timezone}
              onChange={(e) => setWindow({ ...window, timezone: e.target.value })} />
          </FormField>
          <fieldset className="mt-1 text-sm"><legend className="mb-2 font-medium">{d("days")}</legend>
            <div className="flex gap-3">
              {DAYS.map((day) => (
                <label key={day} className="flex items-center gap-1">
                  <input type="checkbox" disabled={!canEdit} checked={window.days.includes(day)}
                    onChange={(e) => setWindow({ ...window, days: e.target.checked ? [...window.days, day].sort() : window.days.filter((x) => x !== day) })} />
                  {d(`day${day}`)}
                </label>
              ))}
            </div>
          </fieldset>
        </div>
      )}
      {settings.window && <p className="text-sm" data-testid="discovery-probe-window-state">
        <StateText tone={settings.inWindow ? "good" : "warn"}>{settings.inWindow ? d("inWindow") : d("outsideWindow")}</StateText></p>}
      {error && <p role="alert" className="text-sm"><StateText tone="bad">{error}</StateText></p>}
      {canEdit && <Button onClick={() => void save()}>{d("save")}</Button>}
    </div>
  );
}
