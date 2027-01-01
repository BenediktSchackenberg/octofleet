"use client";

import type { ReactNode } from "react";
import { ListOrdered } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { StagedRisks } from "@/components/cluster-run-restart-wait";
import type { RunMode, RunWhen } from "@/lib/cluster-runs";

type T = (k: string, p?: Record<string, string | number>) => string;
const WHEN: RunWhen[] = ["window", "now"];
/** The server keeps a reason up to 500 characters */
const REASON_MAX = 500;

/** How a run works: when it changes the cluster (with the reason for a run outside the maintenance window), and whether it
 *  installs first and restarts later */
export interface RunModeChoice { when: RunWhen; whenReason: string; staged: boolean }

/** limit: how many nodes of a staged run install at the same time (0: all) */
export type OutlineChoice = Pick<RunModeChoice, "when" | "staged"> & { limit: number };

/** What a run does, in order: one short sentence per line (locale keys below clusterRuns.outline) */
export function outlineKeys(choice: OutlineChoice): string[] {
  if (choice.staged) return [
    choice.limit === 0 ? "stagedInstall" : choice.limit === 1 ? "stagedInstallOne" : "stagedInstallSome", "stagedHealth", "stagedWait", "stagedCheck",
    choice.when === "now" ? "stagedStartsNow" : "startsWindow",
    "stagedTurn", "nextNode", "rolesBack",
  ];
  return [
    choice.when === "now" ? "startsNow" : "startsWindow",
    "nodeTurn",
    "nextNode",
    "rolesBack",
  ];
}

/** The start dialog's choice, one plain sentence each, and below it what will happen in order */
export function RunModeFields({ t, mode, value, onChange, limit, limitField }: {
  t: T; mode: RunMode; value: RunModeChoice; onChange: (v: RunModeChoice) => void; limit: number; limitField?: ReactNode;
}) {
  const staged = value.staged;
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
              <span className="block text-xs text-muted-foreground">{t(`clusterRuns.when.${when}Hint${staged ? "Staged" : ""}`)}</span>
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
      <label className="flex items-start gap-2">
        <input type="checkbox" className="mt-1" checked={value.staged} data-testid="cluster-run-staged"
          onChange={(e) => onChange({ ...value, staged: e.target.checked })} />
        <span className="min-w-0">
          {t("clusterRuns.stagedChoice.label")}
          <span className="block text-xs text-muted-foreground">{t("clusterRuns.stagedChoice.hint")}</span>
        </span>
      </label>
      {staged && limitField && <div className="pl-6">{limitField}</div>}
      <RunOutline t={t} mode={mode} choice={{ when: value.when, staged, limit }} />
      {staged && <StagedRisks t={t} />}
    </div>
  );
}

export function RunOutline({ t, mode, choice }: { t: T; mode: RunMode; choice: OutlineChoice }) {
  return (
    <div data-testid="cluster-run-outline">
      <h4 className="mb-1 flex items-center gap-1.5 font-medium">
        <ListOrdered className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        {t(mode === "pretend" ? "clusterRuns.outline.titlePretend" : "clusterRuns.outline.title")}
      </h4>
      <ol className="list-decimal space-y-0.5 pl-6">
        {outlineKeys(choice).map((key) => <li key={key}>{t(`clusterRuns.outline.${key}`, { limit: choice.limit })}</li>)}
      </ol>
      {mode !== "pretend" && <p className="mt-1">{t(`clusterRuns.outline.${mode === "confirm" ? "clicks" : choice.staged ? "noClicksStaged" : "noClicks"}`)}</p>}
    </div>
  );
}

/** "now, outside the maintenance window" and "staged" beside a run in the history (nothing for the usual run) */
export function runModeSuffix(t: T, settings: { when?: RunWhen; staged?: boolean } | undefined): string {
  return (settings?.when === "now" ? ` · ${t("clusterRuns.when.short")}` : "") + (settings?.staged ? ` · ${t("clusterRuns.stagedChoice.short")}` : "");
}
