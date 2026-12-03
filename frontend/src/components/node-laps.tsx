"use client";
/* eslint-disable react/jsx-key -- fact rows are [label, value] tuples, not lists: Facts renders each value once in its own row */

import { FactGroup, StateText } from "@/components/ui/facts";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";

/** The node's LAPS policy as the server stores it (security_hardening.laps); null for agents that do not report it */
export interface LapsData {
  state: "windowsLapsAd" | "windowsLapsEntra" | "windowsLapsOff" | "legacy" | "notConfigured" | "unknown";
  policySource: "csp" | "gpo" | "local" | "legacy" | null;
  backupDirectory: number | null;
  passwordAgeDays: number | null;
  passwordLength: number | null;
  passphraseLength: number | null;
  passwordComplexity: number | null;
  administratorAccountName: string | null;
  adPasswordEncryptionEnabled: boolean | null;
  adPasswordEncryptionPrincipal: string | null;
  adEncryptedPasswordHistorySize: number | null;
  adBackupDsrmPassword: boolean | null;
  passwordExpirationProtectionEnabled: boolean | null;
  postAuthenticationResetDelay: number | null;
  postAuthenticationActions: number | null;
  automaticAccountManagementEnabled: boolean | null;
  legacyPolicy: boolean;
  legacyCseInstalled: boolean;
  legacyIgnored: boolean;
  error: string | null;
  // Agents from 0.9.56: the managed account as Windows has it and the newest LAPS problem event of the last
  // 7 days; missing (older agents) or null (not checked) shows nothing
  managedAccountName?: string | null;
  managedAccountBuiltIn?: boolean | null;
  managedAccountExists?: boolean | null;
  managedAccountEnabled?: boolean | null;
  lastIssueEventId?: number | null;
  lastIssueEventTime?: string | null;
}

/** Windows LAPS' defaults for settings the policy does not set (Microsoft Learn, "Configure policy
 *  settings for Windows LAPS"); legacy LAPS has the same for age, length and complexity */
const DEFAULTS = {
  passwordAgeDays: 30, passwordLength: 14, passphraseLength: 6, passwordComplexity: 4,
  adPasswordEncryptionEnabled: true, passwordExpirationProtectionEnabled: true,
  postAuthenticationResetDelay: 24, postAuthenticationActions: 3,
};

const TONE: Record<LapsData["state"], "good" | "warn" | undefined> = {
  windowsLapsAd: "good", windowsLapsEntra: "good", legacy: "good", windowsLapsOff: "warn", notConfigured: "warn", unknown: undefined,
};

/** LAPS on the node's Security tab: which LAPS manages the local administrator password, where the policy
 *  comes from and its settings - a group like Defender or BitLocker. Never a password. */
export function NodeLaps({ laps }: { laps?: LapsData | null }) {
  const { t } = useI18n();
  const l = (key: string, vars?: Record<string, string | number>) => t(`nodeDetail.laps.${key}`, vars);
  if (!laps) return <FactGroup title="LAPS" items={[[t("common.status"), t("nodeDetail.noData")]]} />; // i18n-ignore

  const windows = laps.state === "windowsLapsAd" || laps.state === "windowsLapsEntra";
  const ad = laps.state === "windowsLapsAd" || laps.state === "legacy";
  const managed = windows || laps.state === "legacy";
  /** a setting as set, or Windows LAPS' default marked as such */
  function setting<T extends number | boolean>(set: T | null, fallback: T, show: (v: T) => string): string {
    return set !== null && set !== undefined ? show(set) : l("default", { value: show(fallback) });
  }
  const yesNo = (v: boolean) => (v ? t("common.yes") : t("common.no"));
  const passphrase = (laps.passwordComplexity ?? 0) >= 6;
  // What needs action comes first: LAPS rotates a password nobody can use, or finds no account
  const accountProblem = managed && laps.managedAccountExists === false ? l("accountNotFound")
    : managed && laps.managedAccountEnabled === false ? l("accountDisabled") : null;
  const accountName = laps.managedAccountBuiltIn && laps.managedAccountName
    ? l("builtInAdminNamed", { name: laps.managedAccountName })
    : (laps.administratorAccountName ?? laps.managedAccountName ?? l("builtInAdmin"));

  return (
    <div data-testid="node-laps" className="min-w-0">
      <FactGroup title="LAPS" items={[ // i18n-ignore
        [t("common.status"), accountProblem
          ? <span data-testid="laps-account-problem"><StateText tone="warn">{accountProblem}</StateText> · {l(`state.${laps.state}`)}</span>
          : <StateText tone={TONE[laps.state]}>{l(`state.${laps.state}`)}</StateText>],
        [l("source"), laps.policySource ? l(`sources.${laps.policySource}`) : null],
        [l("account"), managed ? accountName : null],
        [l("accountState"), managed && laps.managedAccountExists !== false && laps.managedAccountEnabled !== null && laps.managedAccountEnabled !== undefined
          ? <StateText tone={laps.managedAccountEnabled ? undefined : "warn"}>{laps.managedAccountEnabled ? l("accountEnabled") : l("accountDisabledShort")}</StateText> : null],
        [l("lastProblem"), laps.lastIssueEventId
          ? <span className="whitespace-normal" title={l("lastProblemHint")}>
              <StateText tone="warn">{l("lastProblemEvent", { id: laps.lastIssueEventId })}</StateText>
              {laps.lastIssueEventTime ? ` · ${formatDateTime(laps.lastIssueEventTime)}` : ""}
              {laps.lastIssueEventId === 10067 && laps.managedAccountEnabled === false ? ` - ${l("event10067")}` : ""}
            </span> : null],
        [l("passwordAge"), managed ? setting(laps.passwordAgeDays, DEFAULTS.passwordAgeDays, (d) => l("days", { days: d })) : null],
        [l("password"), managed ? [
          setting(laps.passwordComplexity, DEFAULTS.passwordComplexity, (c) => (c >= 1 && c <= 8 ? l(`complexity.${c}`) : String(c))),
          passphrase
            ? setting(laps.passphraseLength, DEFAULTS.passphraseLength, (n) => l("words", { count: n }))
            : setting(laps.passwordLength, DEFAULTS.passwordLength, (n) => l("characters", { count: n })),
        ].join(" · ") : null],
        [l("encryption"), windows && ad ? setting(laps.adPasswordEncryptionEnabled, DEFAULTS.adPasswordEncryptionEnabled, (v) => yesNo(v)) : null],
        [l("history"), windows && ad && laps.adEncryptedPasswordHistorySize ? l("historyCount", { count: laps.adEncryptedPasswordHistorySize }) : null],
        [l("dsrm"), windows && ad && laps.adBackupDsrmPassword !== null ? yesNo(laps.adBackupDsrmPassword) : null],
        [l("expirationProtection"), ad && managed ? setting(laps.passwordExpirationProtectionEnabled, laps.state === "legacy" ? false : DEFAULTS.passwordExpirationProtectionEnabled, (v) => yesNo(v)) : null],
        [l("afterUse"), windows ? (laps.postAuthenticationResetDelay === 0 ? l("noAction")
          : [setting(laps.postAuthenticationActions, DEFAULTS.postAuthenticationActions, (a) => ([1, 3, 5, 11].includes(a) ? l(`actions.${a}`) : String(a))), setting(laps.postAuthenticationResetDelay, DEFAULTS.postAuthenticationResetDelay, (h) => l("afterHours", { hours: h }))].join(", "))
          : null],
        [l("automaticAccount"), windows && laps.automaticAccountManagementEnabled ? t("common.yes") : null],
        [l("legacyExtension"), laps.state === "legacy" || laps.legacyPolicy
          ? <StateText tone={laps.state === "legacy" && !laps.legacyCseInstalled ? "warn" : undefined}>
              {laps.legacyCseInstalled ? l("installed") : l("notInstalled")}
            </StateText> : null],
        [l("note"), laps.legacyIgnored ? <span className="whitespace-normal text-amber-500">{l("legacyIgnored")}</span>
          : accountProblem ? <span className="whitespace-normal">{laps.managedAccountExists === false ? l("accountNotFoundHint") : l("accountDisabledHint")}</span>
          : laps.state === "windowsLapsOff" ? <span className="whitespace-normal">{l("offHint")}</span>
          : laps.state === "notConfigured" ? <span className="whitespace-normal">{l("notConfiguredHint")}</span>
          : laps.error ? <span className="text-muted-foreground" title={laps.error}>{t("nodeDetail.hardening.probeFailed")}</span> : null],
      ]} />
    </div>
  );
}
