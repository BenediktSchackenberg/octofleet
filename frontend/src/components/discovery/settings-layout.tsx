"use client";

import type { LucideIcon } from "lucide-react";
import { TriangleAlert } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { BackToSettings } from "@/components/ui/BackToSettings";
import { PageHeader } from "@/components/ui/PageHeader";
import { cn } from "@/lib/utils";

/** Help text is read, not scanned: lines of about 90 characters at most */
export const READABLE = "max-w-[90ch]";

/** The rest of a section's help, closed: one sentence is shown, "More" opens the rest */
export function More({ children, className, label }: { children: React.ReactNode; className?: string; label?: string }) {
  const { t } = useI18n();
  return (
    <details className={cn("group text-sm", className)}>
      <summary className="w-fit cursor-pointer text-muted-foreground underline decoration-dotted underline-offset-2 hover:text-foreground">
        {label ?? t("discovery.more")}</summary>
      <div className="mt-2 space-y-2">{children}</div>
    </details>
  );
}

/**
 * A page below Settings -> Discovery: the back link to the overview (the breadcrumb comes from the route), the
 * title with one sentence of help, and its sections as separate cards with space between them.
 */
export function DiscoverySubPage({ title, help, actions, children, testId }: {
  title: string; help: string; actions?: React.ReactNode; children: React.ReactNode; testId?: string;
}) {
  const { t } = useI18n();
  return (
    <div className="space-y-8 p-6" data-testid={testId}>
      <div>
        <BackToSettings href="/settings/discovery" label={t("discovery.settingsTitle")} />
        <PageHeader title={title} description={help} actions={actions} />
      </div>
      {children}
    </div>
  );
}

/** A section of a settings page as a card of its own: a clear heading, one sentence of help, then the content */
export function SettingsCard({ id, title, icon: Icon, help, action, children, testId }: {
  id?: string; title: string; icon?: LucideIcon; help?: React.ReactNode; action?: React.ReactNode;
  children: React.ReactNode; testId?: string;
}) {
  return (
    <section id={id} data-testid={testId} className="scroll-mt-4 space-y-4 rounded-lg border bg-card p-5">
      <div className="flex items-start justify-between gap-4">
        <div className="space-y-1">
          <h2 className="flex items-center gap-2 text-base font-semibold">
            {Icon && <Icon className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />}{title}</h2>
          {help && <p className={cn(READABLE, "text-sm text-muted-foreground")}>{help}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

/** The one firewall/IDS warning of a page that scans: compact, amber, once */
export function ScanCallout({ text, testId }: { text: string; testId?: string }) {
  return (
    <p role="note" data-testid={testId}
      className={cn(READABLE, "flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm")}>
      <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" aria-hidden="true" />
      <span>{text}</span>
    </p>
  );
}
