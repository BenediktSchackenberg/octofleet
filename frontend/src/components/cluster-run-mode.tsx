"use client";

import { ListOrdered } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { RunMode, RunWhen } from "@/lib/cluster-runs";

type T = (k: string, p?: Record<string, string | number>) => string;
const WHEN: RunWhen[] = ["window", "now"];
/** The server keeps a reason up to 500 characters */
const REASON_MAX = 500;

/** How a run works: when it changes the cluster, and the reason for a run outside the maintenance window */
export interface RunModeChoice { when: RunWhen; whenReason: string }

/** What a run does, in order: one short sentence per line (locale keys below clusterRuns.outline) */
export function outlineKeys(choice: Pick<RunModeChoice, "when">): string[] {
  return [
    choice.when === "now" ? "startsNow" : "startsWindow",
    "nodeTurn",
    "nextNode",
    "rolesBack",
  ];
}

/** The start dialog's choice, one plain sentence each, and below it what will happen in order */
export function RunModeFields({ t, mode, value, onChange }: {
  t: T; mode: RunMode; value: RunModeChoice; onChange: (v: RunModeChoice) => void;
}) {
  return (
    <div className="space-y-3 text-sm" data-testid="cluster-run-mode">
      <fieldset className="space-y-2">
        <legend className="mb-1 font-medium">{t("clusterRuns.when.title")}</legend>
        {WHEN.map((when) => (
          <label key={when} className="flex items-start gap-2">
            <input type="radio" name="cluster-run-when" value={when} checked={value.when === when} className="mt-1"
              onChange={() => onChange({ ...value, when })} data-testid={`cluster-run-when-${when}`} />
            <span className="min-w-0">
              {t(`clusterRuns.when.${when}`)}
              <span className="block text-xs text-muted-foreground">{t(`clusterRuns.when.${when}Hint`)}</span>
            </span>
          </label>
        ))}
      </fieldset>
      {value.when === "now" && mode !== "pretend" && (
        <div className="grid max-w-xl gap-1.5 pl-6">
          <Label htmlFor="cluster-run-when-reason">{t("clusterRuns.when.reason")}</Label>
          <Input id="cluster-run-when-reason" value={value.whenReason} maxLength={REASON_MAX} autoComplete="off"
            onChange={(e) => onChange({ ...value, whenReason: e.target.value })} data-testid="cluster-run-when-reason" />
        </div>
      )}
      <RunOutline t={t} mode={mode} choice={value} />
    </div>
  );
}

export function RunOutline({ t, mode, choice }: { t: T; mode: RunMode; choice: Pick<RunModeChoice, "when"> }) {
  return (
    <div data-testid="cluster-run-outline">
      <h4 className="mb-1 flex items-center gap-1.5 font-medium">
        <ListOrdered className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        {t(mode === "pretend" ? "clusterRuns.outline.titlePretend" : "clusterRuns.outline.title")}
      </h4>
      <ol className="list-decimal space-y-0.5 pl-6">
        {outlineKeys(choice).map((key) => <li key={key}>{t(`clusterRuns.outline.${key}`)}</li>)}
      </ol>
      {mode !== "pretend" && <p className="mt-1">{t(mode === "confirm" ? "clusterRuns.outline.clicks" : "clusterRuns.outline.noClicks")}</p>}
    </div>
  );
}

/** "now, outside the maintenance window" beside a run in the history (nothing for a run in the window) */
export function runModeSuffix(t: T, settings: { when?: RunWhen } | undefined): string {
  return settings?.when === "now" ? ` · ${t("clusterRuns.when.short")}` : "";
}
