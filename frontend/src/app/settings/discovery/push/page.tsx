"use client";

import { useEffect, useState } from "react";
import { Compass, History, KeyRound, Send, ShieldCheck } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { StateText } from "@/components/ui/facts";
import { Button } from "@/components/ui/button";
import { AccountsBlock, type Account } from "@/components/discovery/accounts-block";
import { PushJobsBlock } from "@/components/discovery/push-jobs-block";
import { KnownHostsBlock } from "@/components/discovery/known-hosts-block";
import { INSTALL_WAYS_ID, InstallWays } from "@/components/discovery/install-ways";
import { LOADING, load, type Loaded } from "@/components/discovery/loaded";
import { DiscoverySubPage, More, SettingsCard } from "@/components/discovery/settings-layout";

/**
 * Settings -> Discovery -> Client push: first which way to install agents (client push only where an account
 * already exists on the targets), then the switch, the SSH installation accounts, known hosts and host CAs, and the
 * agent installations
 */
export default function DiscoveryPushPage() {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("discovery:manage");
  const canPush = hasPermission("discovery:push");
  const [accounts, setAccounts] = useState<Loaded<Account[]>>(LOADING);
  const [push, setPushState] = useState<Loaded<boolean>>(LOADING);
  const reload = async () => {
    const [creds, settings] = await Promise.all([
      load("/discovery/credentials", (r: { credentials: Account[] }) => r.credentials.filter((a) => ["ssh", "winrm"].includes(a.kind))),
      load("/client-push/settings", (r: { enabled: boolean }) => r.enabled),
    ]);
    setAccounts(creds); setPushState(settings);
  };
  useEffect(() => { void Promise.resolve().then(reload); }, []);
  const setPush = async (enabled: boolean) => {
    if (await apiClient.put("/client-push/settings", { enabled })) await reload();
  };

  return (
    <DiscoverySubPage title={d("clientPush")} help={d("pushHelp")} testId="discovery-push"
      actions={<Button size="sm" variant="outline" onClick={() => void reload()}>{d("refresh")}</Button>}>
      <SettingsCard id={INSTALL_WAYS_ID} title={d("installWays.title")} icon={Compass} testId={INSTALL_WAYS_ID}>
        <InstallWays bare />
      </SettingsCard>
      <SettingsCard title={d("clientPush")} icon={Send} testId="discovery-push-switch">
        {push.error !== null
          ? <p role="alert" className="text-sm"><StateText tone="bad">{d("loadFailed", { error: push.error })}</StateText></p>
          : <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" disabled={!canEdit || push.data === null} checked={!!push.data}
              onChange={(e) => void setPush(e.target.checked)} />{d("pushEnabled")}
          </label>}
        <More>
          <p className="max-w-[90ch] text-sm text-muted-foreground">{d("pushNote")}</p>
          <p className="max-w-[90ch] text-sm text-muted-foreground">{d("windowsPushOff")}</p>
        </More>
      </SettingsCard>
      <SettingsCard title={d("sshAccounts")} icon={KeyRound} testId="discovery-push-accounts">
        <AccountsBlock kind="ssh" accounts={accounts} canEdit={canEdit} canImport={canPush} onChanged={reload} bare />
      </SettingsCard>
      <SettingsCard title={d("knownHosts.title")} icon={ShieldCheck} testId="discovery-push-known-hosts">
        <KnownHostsBlock canEdit={canPush} bare />
      </SettingsCard>
      <SettingsCard title={t("discovered.installations")} icon={History} help={t("discovered.installationsNote")} testId="discovery-push-jobs">
        <PushJobsBlock manual testId="settings-push-jobs" accounts={accounts.data ?? []} />
      </SettingsCard>
    </DiscoverySubPage>
  );
}
