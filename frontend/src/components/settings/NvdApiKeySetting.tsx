"use client";
import { useEffect, useState } from "react";
import { Check, Eye, EyeOff, Save } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { BusyButton } from "@/components/ui/busy-button";

const FIELD = "h-9 w-full rounded-md border bg-background px-3 text-sm";

/** The NVD API key: a key Octofleet itself uses to call NVD (faster CVE scans). */
export function NvdApiKeySetting() {
  const { t } = useI18n();
  const [nvdApiKey, setNvdApiKey] = useState("");
  const [masked, setMasked] = useState(true);
  const [saved, setSaved] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    apiClient.get<{ value?: string }>(`/settings/nvd_api_key`, { showErrorToast: false })
      .then((data) => {
        if (data?.value) {
          setNvdApiKey(data.value);
          setSaved(true);
        }
      })
      .catch(() => { /* not set yet */ });
  }, []);

  async function save() {
    setSaving(true);
    try {
      const res = await apiClient.put(`/settings/nvd_api_key`, { value: nvdApiKey }, { showErrorToast: false });
      if (res) {
        setSaved(true);
        setMasked(true);
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="max-w-2xl space-y-2 text-sm">
      <label htmlFor="nvd-key" className="block font-medium">{t("settingsPage.nvd.label")}
        <span className="ml-2 font-normal text-muted-foreground">{t("settingsPage.nvd.why")}</span>
      </label>
      <div className="flex gap-2">
        <div className="relative flex-1">
          <input
            id="nvd-key"
            type={masked && saved ? "password" : "text"}
            value={nvdApiKey}
            onChange={(e) => { setNvdApiKey(e.target.value); setSaved(false); }}
            placeholder="45022E44-0009-F111-8368-129478FCB64D" /* i18n-ignore */
            className={`${FIELD} pr-10 font-mono`}
          />
          {saved && (
            <button type="button" onClick={() => setMasked(!masked)}
              aria-label={masked ? t("settingsPage.nvd.show") : t("settingsPage.nvd.hide")}
              className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground">
              {masked ? <Eye className="h-4 w-4" /> : <EyeOff className="h-4 w-4" />}
            </button>
          )}
        </div>
        <BusyButton size="sm" className="h-9" onAction={save} disabled={saving || !nvdApiKey || saved}>
          <Save aria-hidden="true" />
          {saving ? t("settingsPage.saving") : saved ? t("settingsPage.saved") : t("common.save")}
        </BusyButton>
      </div>
      <p className="text-xs text-muted-foreground">
        {t("settingsPage.nvd.get")}{" "}
        <a href="https://nvd.nist.gov/developers/request-an-api-key" target="_blank" rel="noopener noreferrer" className="text-primary hover:underline">nvd.nist.gov/developers/request-an-api-key</a>{/* i18n-ignore: URL */}
      </p>
      {saved && (
        <p className="flex items-center gap-1.5 text-xs text-green-600 dark:text-green-500"><Check className="h-3.5 w-3.5" aria-hidden="true" />{t("settingsPage.nvd.configured")}</p>
      )}
    </div>
  );
}
