"use client";
/* eslint-disable react/jsx-key -- fact rows are [label, value] tuples, each value rendered once */
import { useEffect, useState } from "react";
import { ThemeChoice } from "@/components/ThemeToggle";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { PageHeader } from "@/components/ui/PageHeader";
import { ChevronRight, Plus, type LucideIcon } from "lucide-react";
import { SETTINGS_GROUPS, visiblePages } from "@/lib/navigation";
import { Button } from "@/components/ui/button";
import { Facts } from "@/components/ui/facts";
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

  // The pages by topic (ConfigMgr's Administration workspace and Intune's Tenant administration group them the same way),
  // from the one definition in lib/navigation.ts: each user sees the pages they may read.
  const pages = visiblePages({ hasPermission, clustersShown: true });
  const groups: { title: string; links?: { href: string; icon: LucideIcon; title: string; text: string }[]; content?: React.ReactNode }[] =
    SETTINGS_GROUPS.map((group) => ({
      title: t(group.labelKey),
      links: pages.filter((page) => page.settings === group.id)
        .map((page) => ({ href: page.path, icon: page.icon!, title: t(page.labelKey), text: page.textKey ? t(page.textKey) : "" })),
    })).filter((group) => group.links.length > 0);
  groups.push(
    { title: t("settingsPage.appearance"), content: (
      <div className="flex flex-wrap items-center gap-4 border-y py-2 text-sm">
        <span className="w-[9.5rem] text-muted-foreground">{t("theme.heading")}</span>
        <ThemeChoice />
      </div>
    ) },
    { title: t("settingsPage.systemTitle"), content: (
      <div className="max-w-2xl">
        <Facts items={[[t("settingsPage.apiUrl"), <span className="font-mono">{API_BASE}</span>]]} />
      </div>
    ) },
  );
  // groups and the pages inside them alphabetically, in the user's language
  groups.sort((a, b) => a.title.localeCompare(b.title, locale));
  for (const group of groups) group.links?.sort((a, b) => a.title.localeCompare(b.title, locale));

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

      <div className="space-y-8">
        {groups.map((group) => (
          <section key={group.title} aria-label={group.title}>
            <h2 className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">{group.title}</h2>
            {group.content ?? (
              <ul className="divide-y border-y">
                {group.links?.map(({ href, icon: Icon, title, text }) => (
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
            )}
          </section>
        ))}
      </div>
    </div>
  );
}
