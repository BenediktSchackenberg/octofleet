"use client";

import { useState } from "react";
import Link from "next/link";
import { apiClient } from "@/lib/api-client";
import { copyText } from "@/lib/clipboard";
import { useI18n } from "@/lib/i18n-context";
import { formatDate, formatDateTime } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { SELECT_FIELD } from "@/components/ui/form-field";
import { Button } from "@/components/ui/button";
import { KINDS } from "@/components/discovery/kinds";
import { BusyButton, BusyTextButton } from "@/components/ui/busy-button";

/** Who decided something about a row, and when */
export type Decision = { at: string; by: string | null };
export type InstallRequest = Decision & { pending: boolean };
type Issued = { installCommand: string; linuxCommand: string; expiresAt: string; maxUses: number; waitDays: number };

const REPO_DOCS = "https://github.com/BenediktSchackenberg/octofleet/blob/main";
export const DEPLOY_GUIDES = `${REPO_DOCS}/installer/README.md#deployment`;
export const PUSH_DOCS = `${REPO_DOCS}/docs/discovery/client-push.md#what-the-installation-account-needs`;
/** Kinds that are network or other devices nobody installs an agent on: "Keep as unmanaged device" */
export const UNMANAGED_KINDS = ["switch", "printer", "storage", "appliance", "bmc", "hypervisor"];

const linkClass = "underline hover:text-foreground";

/**
 * "Install agent" on a Windows row: an enrollment token for one install (one use, 24 hours) and its one-liner, shown
 * once, plus the ways to roll the agent out to many computers (GPO, ConfigMgr, Intune). The row then counts as
 * "install requested" until the agent checks in or 7 days pass.
 */
export function InstallPanel({ rowId, onDone }: { rowId: string; onDone: () => void }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.actions.${key}`, vars);
  const [issued, setIssued] = useState<Issued | null>(null);
  const [busy, setBusy] = useState(false);
  const request = async () => {
    setBusy(true);
    const result = await apiClient.post<Issued>(`/discovered/host/${rowId}/install-request`, { platform: "windows" });
    setBusy(false);
    if (result) setIssued(result);
  };
  return (
    <div className="mt-2 max-w-xl space-y-2 whitespace-normal rounded-md border p-3 text-left text-xs" data-testid="discovered-install-panel">
      {!issued ? <>
        <p>{d("installIntro")}</p>
        <div className="flex gap-2">
          <BusyButton size="sm" disabled={busy} onAction={() => request()}>{d("createCommand")}</BusyButton>
          <Button size="sm" variant="outline" onClick={onDone}>{t("common.cancel")}</Button>
        </div>
      </> : <>
        <p><StateText tone="warn">{d("oneTime", { date: formatDateTime(issued.expiresAt), uses: issued.maxUses })}</StateText></p>
        <div className="flex items-center justify-between">
          <span className="font-medium uppercase tracking-wide text-muted-foreground">{d("windowsCommand")}</span>
          <Button size="sm" variant="outline" onClick={() => void copyText(issued.installCommand)}>{d("copy")}</Button>
        </div>
        <pre className="whitespace-pre-wrap break-all rounded bg-muted p-2" data-testid="discovered-install-command">{issued.installCommand}</pre>
        <p className="text-muted-foreground">{d("tracked", { days: issued.waitDays })}</p>
        <Button size="sm" variant="outline" onClick={onDone}>{d("done")}</Button>
      </>}
      <p className="text-muted-foreground">{d("manyComputers")}{" "}
        <a className={linkClass} href={DEPLOY_GUIDES} target="_blank" rel="noreferrer">{d("guides")}</a>{" "}
        {d("orMsi")}{" "}<Link className={linkClass} href="/nodes">{d("addDevice")}</Link></p>
    </div>
  );
}

/** What was decided about a row: install requested (or not installed yet), kept unmanaged, kind set by hand */
export function RowDecisions({ rowId, install, unmanaged, kindSet, canPush, canWrite, onChanged }: {
  rowId: string; install: InstallRequest | null; unmanaged: Decision | null; kindSet: (Decision & { kind: string }) | null;
  canPush: boolean; canWrite: boolean; onChanged: () => void;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.actions.${key}`, vars);
  const who = (decision: Decision) => ({ by: decision.by ?? "-", date: formatDate(decision.at) });
  const cancel = async () => { if (await apiClient.delete(`/discovered/host/${rowId}/install-request`)) onChanged(); };
  const manage = async () => { if (await apiClient.patch(`/discovered/host/${rowId}/unmanaged`, { unmanaged: false })) onChanged(); };
  const rules = async () => { if (await apiClient.patch(`/discovered/host/${rowId}/kind`, { kind: null })) onChanged(); };
  return <>
    {install && <div className="text-xs font-normal" data-testid="discovered-install-requested">
      {install.pending ? <span>{d("requested", who(install))}</span>
        : <StateText tone="warn">{d("notInstalledYet", who(install))}</StateText>}
      {canPush && <> <BusyTextButton className={linkClass} onAction={cancel}>{d("cancelRequest")}</BusyTextButton></>}</div>}
    {unmanaged && <div className="text-xs font-normal text-muted-foreground" data-testid="discovered-unmanaged">
      {d("keptUnmanaged", who(unmanaged))}
      {canWrite && <> <BusyTextButton className={linkClass} onAction={manage}>{d("manageAgain")}</BusyTextButton></>}</div>}
    {kindSet && <div className="text-xs font-normal text-muted-foreground" data-testid="discovered-kind-set">
      {d("kindSetBy", { ...who(kindSet), kind: t(`discovered.kinds.${kindSet.kind}`) })}
      {canWrite && <> <BusyTextButton className={linkClass} onAction={rules}>{d("backToRules")}</BusyTextButton></>}</div>}
  </>;
}

/** The rows chosen on the page: one decision for all of them, their CSV, or Install agent on them (the install dialog
 * with the host count and the pre-check per host; only devices from discovery, not PXE rows) */
export function BulkBar({ keys, onClear, onDone, onInstall }: {
  keys: string[]; onClear: () => void; onDone: () => void; onInstall?: () => void;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.actions.${key}`, vars);
  const [error, setError] = useState<string | null>(null);
  const run = async (action: string, kind?: string) => {
    if (await apiClient.post("/discovered/bulk", { keys, action, kind })) { onClear(); onDone(); }
  };
  const exportRows = async () => {
    setError(await apiClient.download(`/discovered/export?keys=${encodeURIComponent(keys.join(","))}`, "discovered.csv"));
  };
  if (!keys.length) return null;
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-md border bg-muted/40 px-3 py-2 text-sm" role="region"
      aria-label={d("bulk")} data-testid="discovered-bulk">
      <span className="font-medium">{d("chosen", { n: keys.length })}</span>
      <select aria-label={d("setKind")} className={SELECT_FIELD} value="" data-testid="discovered-bulk-kind"
        onChange={(ev) => ev.target.value && void run("kind", ev.target.value)}>
        <option value="">{d("setKind")}</option>
        {KINDS.filter((k) => k !== "unknown").map((k) => <option key={k} value={k}>{t(`discovered.kinds.${k}`)}</option>)}
      </select>
      <BusyButton size="sm" variant="outline" onAction={() => run("unmanaged")}>{d("keepUnmanaged")}</BusyButton>
      <BusyButton size="sm" variant="outline" onAction={() => run("ignore")}>{t("discovered.ignore")}</BusyButton>
      <BusyButton size="sm" variant="outline" onAction={() => exportRows()}>{t("discovered.export")}</BusyButton>
      {onInstall && <Button size="sm" variant="outline" disabled={!keys.some((key) => key.startsWith("host:"))} onClick={onInstall}
        data-testid="discovered-bulk-install">{t("discovered.install")}</Button>}
      <button type="button" className="text-muted-foreground underline hover:text-foreground" onClick={onClear}>{d("clearChoice")}</button>
      {error && <span role="alert"><StateText tone="bad">{t("discovered.exportFailed", { error })}</StateText></span>}
    </div>
  );
}

/** For a Linux row without an installation account: what SSH push needs, in one line */
export function PushPrerequisites() {
  const { t } = useI18n();
  return (
    <p className="mt-1 text-right text-xs text-muted-foreground [&>*]:whitespace-nowrap" data-testid="discovered-push-needs"
      title={t("discovered.actions.pushNeeds")}>
      <span>{t("discovered.actions.pushNeedsShort")}</span><br />
      <Link className={linkClass} href="/settings/discovery/push">{t("discovered.actions.addAccount")}</Link>{" - "}
      <a className={linkClass} href={PUSH_DOCS} target="_blank" rel="noreferrer" title={t("discovered.actions.pushNeeds")}>
        {t("discovered.actions.docs")}</a></p>
  );
}
