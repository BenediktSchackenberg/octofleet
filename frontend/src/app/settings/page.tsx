"use client";
/* eslint-disable react/jsx-key -- fact rows are [label, value] tuples, each value rendered once */
import { apiClient } from "@/lib/api-client";

import { useEffect, useState } from "react";
import { ThemeChoice } from "@/components/ThemeToggle";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { PageHeader } from "@/components/ui/PageHeader";
import { Key, Users, Shield, Lock, Bell, BellRing, Clock, Network, Rocket, Bug, Save, Eye, EyeOff, Check, ChevronRight, Database, Palette, Plug, Plus, ScrollText, Server, Settings, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Facts, Section } from "@/components/ui/facts";
import { useI18n } from "@/lib/i18n-context";
import { useAuth } from "@/lib/auth-context";
import { API_BASE } from '@/lib/api-config';
import { OnboardingDialog } from "@/components/onboarding-dialog";



export default function SettingsPage() {
  const searchParams = useSearchParams();
  const [showOnboardingDialog, setShowOnboardingDialog] = useState(false);
  const { t } = useI18n();
  const { hasPermission } = useAuth();

  // System Settings
  const [nvdApiKey, setNvdApiKey] = useState("");
  const [nvdApiKeyMasked, setNvdApiKeyMasked] = useState(true);
  const [nvdApiKeySaved, setNvdApiKeySaved] = useState(false);
  const [savingNvdKey, setSavingNvdKey] = useState(false);

  useEffect(() => {
    fetchSettings();
  }, []);

  useEffect(() => {
    if (searchParams.get("tab") === "onboarding") {
      setShowOnboardingDialog(true);
    }
  }, [searchParams]);

  async function fetchSettings() {
    try {
      const data = await apiClient.get<{ value?: string }>(`/settings/nvd_api_key`, { showErrorToast: false });
      if (data) {
        if (data.value) {
          setNvdApiKey(data.value);
          setNvdApiKeySaved(true);
        }
      }
    } catch (e) {
      // Setting doesn't exist yet, that's ok
    }
  }

  async function saveNvdApiKey() {
    setSavingNvdKey(true);
    try {
      const res = await apiClient.put(`/settings/nvd_api_key`, { value: nvdApiKey }, { showErrorToast: false });
      if (res) {
        setNvdApiKeySaved(true);
        setNvdApiKeyMasked(true);
      }
    } finally {
      setSavingNvdKey(false);
    }
  }

  const FIELD = "h-9 w-full rounded-md border bg-background px-3 text-sm";
  const links = [
    { href: "/settings/security", icon: Lock, title: t("settingsPage.links.security"), text: t("settingsPage.links.securityText") },
    { href: "/settings/provisioning", icon: Rocket, title: t("settingsPage.links.provisioning"), text: t("settingsPage.links.provisioningText") },
    { href: "/users", icon: Users, title: t("settingsPage.links.users"), text: t("settingsPage.links.usersText") },
    { href: "/api-keys", icon: Key, title: t("settingsPage.links.apiKeys"), text: t("settingsPage.links.apiKeysText") },
    { href: "/audit", icon: Shield, title: t("settingsPage.links.audit"), text: t("settingsPage.links.auditText") },
    { href: "/alerts", icon: Bell, title: t("settingsPage.links.alerts"), text: t("settingsPage.links.alertsText") },
    { href: "/settings/device-notifications", icon: BellRing, title: t("settingsPage.links.deviceNotifications"), text: t("settingsPage.links.deviceNotificationsText") },
    { href: "/settings/failover-clusters", icon: Network, title: t("settingsPage.links.failoverClusters"), text: t("settingsPage.links.failoverClustersText") },
    { href: "/settings/maintenance-windows", icon: Clock, title: t("settingsPage.links.maintenance"), text: t("settingsPage.links.maintenanceText") },
    { href: "/settings/vulnerability-mappings", icon: Bug, title: t("settingsPage.links.vulnMatching"), text: t("settingsPage.links.vulnMatchingText") },
    { href: "/settings/mitigations", icon: ShieldCheck, title: t("settingsPage.links.mitigations"), text: t("settingsPage.links.mitigationsText") },
    { href: "/settings/retention", icon: Database, title: t("settingsPage.links.retention"), text: t("settingsPage.links.retentionText") },
    { href: "/settings/logging", icon: ScrollText, title: t("settingsPage.links.logging"), text: t("settingsPage.links.loggingText") },
  ];

  return (
    <div className="p-6 space-y-10">
      <PageHeader
        title={t("settingsPage.title")}
        description={t("settingsPage.description")}
        actions={hasPermission("settings:write") ? (
          <OnboardingDialog
            open={showOnboardingDialog}
            onOpenChange={setShowOnboardingDialog}
            trigger={<Button size="sm" variant="outline"><Plus aria-hidden="true" />{t("settingsPage.addDevice")}</Button>}
          />
        ) : undefined}
      />

      <Section title={t("settingsPage.pagesTitle")} icon={Settings}>
        <ul className="divide-y border-y">
          {links.map(({ href, icon: Icon, title, text }) => (
            <li key={href}>
              <Link href={href} className="group flex items-center gap-3 py-2 text-sm hover:bg-muted/40">
                <Icon className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                <span className="font-medium">{title}</span>
                <span className="text-muted-foreground">{text}</span>
                <ChevronRight className="ml-auto h-4 w-4 text-muted-foreground group-hover:text-foreground" aria-hidden="true" />
              </Link>
            </li>
          ))}
        </ul>
      </Section>

      <Section title={t("settingsPage.appearance")} icon={Palette}>
        <div className="flex flex-wrap items-center gap-4 text-sm">
          <span className="w-[9.5rem] text-muted-foreground">{t("theme.heading")}</span>
          <ThemeChoice />
        </div>
      </Section>

      <Section title={t("settingsPage.integrations")} icon={Plug}>
        <div className="max-w-2xl space-y-2 text-sm">
          <label htmlFor="nvd-key" className="block font-medium">{t("settingsPage.nvd.label")}
            <span className="ml-2 font-normal text-muted-foreground">{t("settingsPage.nvd.why")}</span>
          </label>
          <div className="flex gap-2">
            <div className="relative flex-1">
              <input
                id="nvd-key"
                type={nvdApiKeyMasked && nvdApiKeySaved ? "password" : "text"}
                value={nvdApiKey}
                onChange={(e) => { setNvdApiKey(e.target.value); setNvdApiKeySaved(false); }}
                placeholder="45022E44-0009-F111-8368-129478FCB64D" /* i18n-ignore */
                className={`${FIELD} pr-10 font-mono`}
              />
              {nvdApiKeySaved && (
                <button type="button" onClick={() => setNvdApiKeyMasked(!nvdApiKeyMasked)}
                  aria-label={nvdApiKeyMasked ? t("settingsPage.nvd.show") : t("settingsPage.nvd.hide")}
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground">
                  {nvdApiKeyMasked ? <Eye className="h-4 w-4" /> : <EyeOff className="h-4 w-4" />}
                </button>
              )}
            </div>
            <Button size="sm" className="h-9" onClick={saveNvdApiKey} disabled={savingNvdKey || !nvdApiKey || nvdApiKeySaved}>
              <Save aria-hidden="true" />
              {savingNvdKey ? t("settingsPage.saving") : nvdApiKeySaved ? t("settingsPage.saved") : t("common.save")}
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">
            {t("settingsPage.nvd.get")}{" "}
            <a href="https://nvd.nist.gov/developers/request-an-api-key" target="_blank" rel="noopener noreferrer" className="text-primary hover:underline">nvd.nist.gov/developers/request-an-api-key</a>{/* i18n-ignore: URL */}
          </p>
          {nvdApiKeySaved && (
            <p className="flex items-center gap-1.5 text-xs text-green-600 dark:text-green-500"><Check className="h-3.5 w-3.5" aria-hidden="true" />{t("settingsPage.nvd.configured")}</p>
          )}
        </div>
      </Section>

      <Section title={t("settingsPage.systemTitle")} icon={Server}>
        <div className="max-w-2xl">
          <Facts items={[[t("settingsPage.apiUrl"), <span className="font-mono">{API_BASE}</span>]]} />
        </div>
      </Section>

      {/* Agents register through "Add device" (above) and are approved on the Tasks page. The old
          "Enrollment tokens" box handed out tokens that the server never stored or checked
          (GET /enrollment-tokens is a stub that always answers an empty list), so it is gone. */}
    </div>
  );
}
