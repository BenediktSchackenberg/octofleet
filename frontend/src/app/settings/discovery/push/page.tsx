"use client";

import { useEffect, useState, useRef } from "react";
import { Compass, History, KeyRound, Radar, Send, ShieldCheck } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { StateText } from "@/components/ui/facts";
import { Button } from "@/components/ui/button";
import { RefreshButton } from "@/components/ui/busy-button";
import { AccountsBlock, type Account } from "@/components/discovery/accounts-block";
import { PushJobsBlock } from "@/components/discovery/push-jobs-block";
import { HostKeysLine } from "@/components/discovery/host-keys-block";
import { AgentPresenceSetting } from "@/components/discovery/agent-presence";
import { INSTALL_WAYS_ID, InstallWays } from "@/components/discovery/install-ways";
import { LOADING, load, type Loaded } from "@/components/discovery/loaded";
import { DiscoverySubPage, More, SettingsCard } from "@/components/discovery/settings-layout";

const PUSH_DOCS = "https://github.com/BenediktSchackenberg/octofleet/blob/main/docs/discovery/client-push.md";

/**
 * Settings -> Discovery -> Client push: first which way to install agents (client push only where an account
 * already exists on the targets), then the switch, the SSH installation accounts, a line on the trusted host keys (their own page), the
 * agent installations, and when an agent counts as removed or lost
 */
export default function DiscoveryPushPage() {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  const { hasPermission } = useAuth();
  const addAccount = useRef<(() => void) | null>(null);
  const canEdit = hasPermission("discovery:manage");
  const canPush = hasPermission("discovery:push");
  const [accounts, setAccounts] = useState<Loaded<Account[]>>(LOADING);
  const [push, setPushState] = useState<Loaded<boolean>>(LOADING);
  const loadAll = async () => {
    const [creds, settings] = await Promise.all([
      load("/discovery/credentials", (r: { credentials: Account[] }) => r.credentials.filter((a) => ["ssh", "winrm"].includes(a.kind))),
      load("/client-push/settings", (r: { enabled: boolean }) => r.enabled),
    ]);
    setAccounts(creds); setPushState(settings);
    return creds.error === null && settings.error === null;
  };
  const reload = async () => { await loadAll(); };
  useEffect(() => { void Promise.resolve().then(loadAll); }, []);
  const setPush = async (enabled: boolean) => {
    if (await apiClient.put("/client-push/settings", { enabled })) await reload();
  };

  return (
    <DiscoverySubPage title={d("clientPush")} help={d("pushHelp")} testId="discovery-push"
      actions={<RefreshButton onRefresh={loadAll} label={d("refresh")} />}>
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
          <p className="text-sm"><a className="text-primary underline-offset-2 hover:underline" href={PUSH_DOCS} target="_blank"
            rel="noreferrer" data-testid="discovery-push-docs">{d("pushDocsLink")}</a></p>
        </More>
      </SettingsCard>
      <SettingsCard title={d("sshAccounts")} icon={KeyRound} testId="discovery-push-accounts"
        action={canEdit ? <Button size="sm" onClick={() => addAccount.current?.()} data-testid="discovery-ssh-account-add">
          {d("addSshAccount")}</Button> : undefined}>
        <AccountsBlock kind="ssh" accounts={accounts} canEdit={canEdit} canImport={canPush} onChanged={reload} bare addRef={addAccount} />
      </SettingsCard>
      <SettingsCard id="discovery-known-hosts" title={d("hostKeys.title")} icon={ShieldCheck} testId="discovery-push-known-hosts">
        <HostKeysLine />
      </SettingsCard>
      {/* user 2026-12-20: the agent presence was too far down to find - the long installations list comes last */}
      <SettingsCard id="discovery-agent-presence" title={d("presence.title")} icon={Radar} testId="discovery-push-presence">
        <AgentPresenceSetting canEdit={canEdit} />
      </SettingsCard>
      <SettingsCard title={t("discovered.installations")} icon={History} help={t("discovered.installationsNote")} testId="discovery-push-jobs">
        <PushJobsBlock manual testId="settings-push-jobs" accounts={accounts.data ?? (accounts.error === null ? null : [])} />
      </SettingsCard>
    </DiscoverySubPage>
  );
}
