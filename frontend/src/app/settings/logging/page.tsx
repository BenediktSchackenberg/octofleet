"use client";
import { BackToSettings } from "@/components/ui/BackToSettings";
import { PageHeader } from "@/components/ui/PageHeader";
import { Section } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableRow } from "@/components/ui/table";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { ScrollText, Save } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { BusyButton } from "@/components/ui/busy-button";

type Level = "error" | "warning" | "info" | "debug";
type AccessLog = "all" | "errors_slow" | "off";
interface Setting { level: Level; access_log: AccessLog; slow_ms: number; components: Record<string, Level> }
interface Answer extends Setting { component_names: string[] }

const LEVELS: Level[] = ["error", "warning", "info", "debug"];
const ACCESS: AccessLog[] = ["all", "errors_slow", "off"];

function sameSetting(a: Setting, b: Setting) {
  const keys = new Set([...Object.keys(a.components), ...Object.keys(b.components)]);
  return a.level === b.level && a.access_log === b.access_log && a.slow_ms === b.slow_ms
    && [...keys].every((k) => a.components[k] === b.components[k]);
}

/**
 * Admin -> Settings -> Logging: the backend's log level, a level per component (#330) and which HTTP
 * requests get a line. Applies at once, without a restart; the default (info, every request) is how the
 * backend logged before.
 */
export default function LoggingSettingsPage() {
  const { t } = useI18n();
  const { token, hasPermission } = useAuth();
  const canEdit = hasPermission("settings:write");
  const [saved, setSaved] = useState<Setting | null>(null);
  const [draft, setDraft] = useState<Setting | null>(null);
  const [componentNames, setComponentNames] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!token) return;
    apiClient.get<Answer>("/settings/logging", { showErrorToast: false }).then((s) => {
      if (s) {
        const components = s.components ?? {};
        setSaved({ ...s, components });
        setComponentNames(s.component_names ?? []);
        setDraft({ level: s.level, access_log: s.access_log, slow_ms: s.slow_ms, components: { ...components } });
      }
    });
  }, [token]);

  function setComponentLevel(name: string, level: string) {
    if (!draft) return;
    const components = { ...draft.components };
    if (level) components[name] = level as Level; else delete components[name];
    setDraft({ ...draft, components });
  }

  async function save() {
    if (!draft) return;
    setSaving(true);
    const res = await apiClient.request<Answer>("/settings/logging", {
      method: "PUT", body: JSON.stringify(draft), headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    setSaving(false);
    if (res.ok && res.data) {
      setSaved(res.data);
      toast.success(t("loggingPage.saved"));
    } else {
      toast.error(t("loggingPage.saveFailed"), { description: res.error ?? undefined });
    }
  }

  const dirty = !!draft && !!saved && !sameSetting(draft, saved);
  const FIELD = "rounded-md border bg-background px-2 py-1";
  return (
    <div className="p-6 space-y-10">
      <div>
        <BackToSettings />
        <PageHeader title={t("loggingPage.title")} description={t("loggingPage.subtitle")} />
      </div>
        {!draft ? (
          <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
        ) : (
          <Section title={t("loggingPage.settingsTitle")} icon={ScrollText}>
          <div className="max-w-3xl space-y-6 text-sm">
            <label className="block space-y-1">
              <span className="font-medium">{t("loggingPage.level")}</span>
              <select value={draft.level} disabled={!canEdit} onChange={(e) => setDraft({ ...draft, level: e.target.value as Level })}
                className={`block ${FIELD}`}>
                {LEVELS.map((l) => <option key={l} value={l}>{t(`loggingPage.levels.${l}`)}</option>)}
              </select>
              <span className="block text-xs text-muted-foreground">{t("loggingPage.levelHint")}</span>
            </label>

            {componentNames.length > 0 && (
              <div className="space-y-2">
                <div>
                  <span className="font-medium">{t("loggingPage.components")}</span>
                  <span className="block text-xs text-muted-foreground">{t("loggingPage.componentsHint")}</span>
                </div>
                <Table>
                  <TableBody>
                    {componentNames.map((c) => (
                      <TableRow key={c}>
                        <TableCell className="align-top"><code>[{c}]</code></TableCell>
                        <TableCell className="whitespace-normal text-muted-foreground">{t(`loggingPage.componentInfo.${c}`)}</TableCell>
                        <TableCell className="text-right">
                          <select value={draft.components[c] ?? ""} disabled={!canEdit} aria-label={c}
                            onChange={(e) => setComponentLevel(c, e.target.value)}
                            className={FIELD}>
                            <option value="">{t("loggingPage.sameAsLevel")}</option>
                            {LEVELS.map((l) => <option key={l} value={l}>{t(`loggingPage.componentLevels.${l}`)}</option>)}
                          </select>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}

            <fieldset className="space-y-2">
              <legend className="font-medium mb-1">{t("loggingPage.accessLog")}</legend>
              {ACCESS.map((a) => (
                <label key={a} className="flex items-center gap-2">
                  <input type="radio" name="access-log" value={a} checked={draft.access_log === a} disabled={!canEdit}
                    onChange={() => setDraft({ ...draft, access_log: a })} />
                  {t(`loggingPage.access.${a}`)}
                  {a === "errors_slow" && draft.access_log === "errors_slow" && (
                    <input type="number" min={10} max={600000} value={draft.slow_ms} disabled={!canEdit}
                      aria-label={t("loggingPage.slowMs")}
                      onChange={(e) => setDraft({ ...draft, slow_ms: Number(e.target.value) })}
                      className={`w-24 ${FIELD}`} />
                  )}
                  {a === "errors_slow" && draft.access_log !== "errors_slow" && <span>{draft.slow_ms}</span>}
                  {a === "errors_slow" && <span>{t("loggingPage.slowMsUnit")}</span>}
                </label>
              ))}
              <span className="block text-xs text-muted-foreground">{t("loggingPage.accessHint")}</span>
            </fieldset>

            <p className="text-xs text-muted-foreground">{t("loggingPage.rotationHint")}</p>
            {canEdit && (
              <BusyButton type="button" size="sm" onAction={save} disabled={!dirty || saving}>
                <Save aria-hidden="true" /> {saving ? t("loggingPage.saving") : t("common.save")}
              </BusyButton>
            )}
          </div>
          </Section>
        )}
    </div>
  );
}
