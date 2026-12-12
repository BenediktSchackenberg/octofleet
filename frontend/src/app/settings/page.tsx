"use client";
/* eslint-disable react/jsx-key -- fact rows are [label, value] tuples, each value rendered once */
import { useEffect, useState } from "react";
import { ThemeChoice } from "@/components/ThemeToggle";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { PageHeader } from "@/components/ui/PageHeader";
import { Key, Users, Shield, Lock, Bell, Clock, Rocket, Bug, ChevronRight, Database, Palette, Plus, ScrollText, Server, Settings, ShieldCheck, type LucideIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Facts, Section } from "@/components/ui/facts";
import { useI18n } from "@/lib/i18n-context";
import { useAuth } from "@/lib/auth-context";
import { API_BASE } from '@/lib/api-config';
import { OnboardingDialog } from "@/components/onboarding-dialog";



export default function SettingsPage() {
  const searchParams = useSearchParams();
  const [showOnboardingDialog, setShowOnboardingDialog] = useState(false);
  const { t, locale } = useI18n();
  const { hasPermission } = useAuth();

  useEffect(() => {
    if (searchParams.get("tab") === "onboarding") {
      setShowOnboardingDialog(true);
    }
  }, [searchParams]);

  // Settings pages by topic (ConfigMgr's Administration workspace and Intune's Tenant administration
  // group them the same way); inside a group sorted by the title in the user's language.
  const groups: { title: string; links: { href: string; icon: LucideIcon; title: string; text: string }[] }[] = [
    { title: t("settingsPage.groups.access"), links: [
      { href: "/api-keys", icon: Key, title: t("settingsPage.links.apiKeys"), text: t("settingsPage.links.apiKeysText") },
      { href: "/audit", icon: Shield, title: t("settingsPage.links.audit"), text: t("settingsPage.links.auditText") },
      { href: "/settings/security", icon: Lock, title: t("settingsPage.links.security"), text: t("settingsPage.links.securityText") },
      { href: "/users", icon: Users, title: t("settingsPage.links.users"), text: t("settingsPage.links.usersText") },
    ] },
    { title: t("settingsPage.groups.deployment"), links: [
      { href: "/settings/maintenance-windows", icon: Clock, title: t("settingsPage.links.maintenance"), text: t("settingsPage.links.maintenanceText") },
      { href: "/settings/provisioning", icon: Rocket, title: t("settingsPage.links.provisioning"), text: t("settingsPage.links.provisioningText") },
    ] },
    { title: t("settingsPage.groups.vulnerabilities"), links: [
      { href: "/settings/mitigations", icon: ShieldCheck, title: t("settingsPage.links.mitigations"), text: t("settingsPage.links.mitigationsText") },
      { href: "/settings/vulnerability-mappings", icon: Bug, title: t("settingsPage.links.vulnMatching"), text: t("settingsPage.links.vulnMatchingText") },
    ] },
    { title: t("settingsPage.groups.notifications"), links: [
      { href: "/alerts", icon: Bell, title: t("settingsPage.links.alerts"), text: t("settingsPage.links.alertsText") },
    ] },
    { title: t("settingsPage.groups.data"), links: [
      { href: "/settings/logging", icon: ScrollText, title: t("settingsPage.links.logging"), text: t("settingsPage.links.loggingText") },
      { href: "/settings/retention", icon: Database, title: t("settingsPage.links.retention"), text: t("settingsPage.links.retentionText") },
    ] },
  ];
  for (const group of groups) group.links.sort((a, b) => a.title.localeCompare(b.title, locale));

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
        <div className="space-y-6">
          {groups.map((group) => (
            <div key={group.title}>
              <h3 className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">{group.title}</h3>
              <ul className="divide-y border-y">
                {group.links.map(({ href, icon: Icon, title, text }) => (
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
            </div>
          ))}
        </div>
      </Section>

      <Section title={t("settingsPage.appearance")} icon={Palette}>
        <div className="flex flex-wrap items-center gap-4 text-sm">
          <span className="w-[9.5rem] text-muted-foreground">{t("theme.heading")}</span>
          <ThemeChoice />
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
