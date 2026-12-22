"use client";

import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { StateText } from "@/components/ui/facts";
import { FormField } from "@/components/ui/form-field";
import { Textarea } from "@/components/ui/textarea";
import { SUBHEADING } from "./accounts-block";
import { load } from "./loaded";
import { BusyButton } from "@/components/ui/busy-button";

type NeighborSettings = { skipInterfaces: string[]; defaults: string[] };

/**
 * Settings -> Discovery -> Passive neighbor discovery -> Interfaces to skip: container and virtual bridges whose
 * neighbors are not devices (docker0, br-*, veth*, Hyper-V's Default Switch, WSL). One shell-style pattern per line,
 * case-sensitive like interface names; agents get the list with their policy and the server checks it again.
 */
export function NeighborSettingsBlock({ canEdit, bare = false }: { canEdit: boolean; bare?: boolean }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  const [settings, setSettings] = useState<NeighborSettings | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    // an older server (or another answer) without the lists: nothing to show rather than a broken page
    void load("/discovery/neighbor-settings", (r: Partial<NeighborSettings>) => ({
      skipInterfaces: Array.isArray(r?.skipInterfaces) ? r.skipInterfaces : [],
      defaults: Array.isArray(r?.defaults) ? r.defaults : [] })).then((found) => {
      if (found.data) { setSettings(found.data); setText(found.data.skipInterfaces.join("\n")); }
      setError(found.error);
    });
  }, []);

  const save = async (patterns: string[]) => {
    const result = await apiClient.request<{ skipInterfaces: string[] }>("/discovery/neighbor-settings", {
      method: "PUT", showErrorToast: false, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ skipInterfaces: patterns }),
    });
    if (!result.ok || !result.data) { setError(result.error); return; }
    const saved = Array.isArray(result.data.skipInterfaces) ? result.data.skipInterfaces : patterns;
    setText(saved.join("\n"));
    setSettings((s) => (s ? { ...s, skipInterfaces: saved } : s));
    setError(null);
    setSaved(true);
  };
  const patterns = text.split(/\n+/).map((line) => line.trim()).filter(Boolean);

  return (
    <div className="mt-8" data-testid="discovery-neighbor-settings">
      {!bare && <h3 className={SUBHEADING}>{d("skipInterfaces")}</h3>}
      <p className="mb-4 max-w-4xl text-sm text-muted-foreground">{d("skipInterfacesNote")}</p>
      {settings && (
        <div className="space-y-3">
          <FormField label={d("skipInterfacesField")} htmlFor="discovery-skip-interfaces" help={d("skipInterfacesHelp")} className="max-w-md">
            <Textarea id="discovery-skip-interfaces" rows={6} value={text} disabled={!canEdit} className="font-mono text-xs"
              placeholder={settings.defaults.join("\n")} onChange={(e) => { setText(e.target.value); setSaved(false); }} />
          </FormField>
          {canEdit && <div className="flex gap-2">
            <BusyButton size="sm" onAction={() => save(patterns)}>{d("saveSkipInterfaces")}</BusyButton>
            <BusyButton size="sm" variant="outline" onAction={() => save(settings.defaults)}>{d("defaultSkipInterfaces")}</BusyButton>
          </div>}
          {saved && <p role="status" className="text-sm"><StateText tone="good">{d("skipInterfacesSaved")}</StateText></p>}
        </div>
      )}
      {error && <p role="alert" className="text-sm"><StateText tone="bad">{error}</StateText></p>}
    </div>
  );
}
