"use client";

import { useEffect, useState, useRef } from "react";
import { FolderTree, KeyRound, Server, ShieldCheck } from "lucide-react";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { Button } from "@/components/ui/button";
import { AccountsBlock, type Account } from "@/components/discovery/accounts-block";
import { AgentSourcesBlock } from "@/components/discovery/agent-sources-block";
import { CertificatesBlock, type TrustedCertificate } from "@/components/discovery/certificates-block";
import { SourcesBlock, type Source } from "@/components/discovery/sources-block";
import { LOADING, load, type Loaded } from "@/components/discovery/loaded";
import { DiscoverySubPage, More, SettingsCard } from "@/components/discovery/settings-layout";
import { StatusCard } from "@/components/discovery/status-rows";

const AD_DOCS = "https://github.com/BenediktSchackenberg/octofleet/blob/main/docs/discovery/active-directory.md";

/**
 * Settings -> Discovery -> Active Directory: first the sources read through a domain-joined agent (#610,
 * recommended: Kerberos, signed and sealed, no account), then the server-side LDAPS sources (optional; with each
 * scan's result and, in full, its error and the skipped DCs - the one place an AD error is shown in full), their
 * read accounts and the trusted certificates.
 */
export default function DiscoveryAdPage() {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  const { hasPermission } = useAuth();
  const addAccount = useRef<(() => void) | null>(null);
  const canEdit = hasPermission("discovery:manage");
  const [accounts, setAccounts] = useState<Loaded<Account[]>>(LOADING);
  const [sources, setSources] = useState<Loaded<Source[]>>(LOADING);
  const [certificates, setCertificates] = useState<Loaded<TrustedCertificate[]>>(LOADING);
  const [version, setVersion] = useState(0);
  // one list from /discovery/sources, by mode: the agent card shows the agent sources, the LDAPS card the others
  const ldapSources: Loaded<Source[]> = { ...sources, data: sources.data?.filter((s) => s.mode !== "agent") ?? null };
  const reload = async () => {
    const [creds, src, trusted] = await Promise.all([
      load("/discovery/credentials", (r: { credentials: Account[] }) => r.credentials.filter((a) => a.kind === "ad")),
      load("/discovery/sources", (r: { sources: Source[] }) => r.sources),
      load("/discovery/trusted-certificates", (r: { certificates: TrustedCertificate[] }) => r.certificates),
    ]);
    setAccounts(creds); setSources(src); setCertificates(trusted); setVersion((v) => v + 1);
  };
  useEffect(() => { void Promise.resolve().then(reload); }, []);

  return (
    <DiscoverySubPage title={d("adTitle")} help={d("adHelp")} testId="discovery-ad"
      actions={<Button size="sm" variant="outline" onClick={() => void reload()}>{d("refresh")}</Button>}>
      <More>
        <p className="max-w-[90ch] text-sm text-muted-foreground" data-testid="discovery-ad-note">{d("adNote")}</p>
        <p className="text-sm"><a className="text-primary underline-offset-2 hover:underline" href={AD_DOCS} target="_blank"
          rel="noreferrer">{d("docsLink")}</a></p>
      </More>
      <SettingsCard title={`${t("discoveryAgent.title")} · ${t("discoveryAgent.recommended")}`} icon={Server}
        help={t("discoveryAgent.note")} testId="discovery-ad-agent">
        {sources.data ? <AgentSourcesBlock sources={sources.data} onChange={reload} canEdit={canEdit} bare />
          : <p className="text-sm text-muted-foreground">{sources.error !== null ? d("loadFailed", { error: sources.error }) : t("common.loading")}</p>}
      </SettingsCard>
      <SettingsCard title={`${t("discoveryAgent.ldapsTitle")} · ${t("discoveryAgent.optional")}`} icon={FolderTree} testId="discovery-ad-sources">
        <SourcesBlock sources={ldapSources} accounts={accounts.data ?? []} canEdit={canEdit} onChanged={reload} bare />
      </SettingsCard>
      <SettingsCard title={d("adAccounts")} icon={KeyRound} testId="discovery-ad-accounts"
        action={canEdit ? <Button size="sm" onClick={() => addAccount.current?.()} data-testid="discovery-ad-account-add">
          {d("addAdAccount")}</Button> : undefined}>
        <AccountsBlock kind="ad" accounts={accounts} canEdit={canEdit} onChanged={reload} bare addRef={addAccount} />
      </SettingsCard>
      <SettingsCard title={d("certificates")} icon={ShieldCheck} testId="discovery-ad-certificates">
        <CertificatesBlock certificates={certificates} canEdit={canEdit} onChanged={reload} bare />
      </SettingsCard>
      <StatusCard pick={(m) => m.startsWith("ad:") || m.startsWith("addc:") || m === "ad_dns"} version={version} />
    </DiscoverySubPage>
  );
}
