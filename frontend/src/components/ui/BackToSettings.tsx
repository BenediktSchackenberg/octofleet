"use client";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";

/** The same back link on every page that is opened from Settings: "<- Settings" above the title (or, on a page
 * below a settings page, "<- <that page>"). */
export function BackToSettings({ href = "/settings", label }: { href?: string; label?: string } = {}) {
  const { t } = useI18n();
  return (
    <Link href={href} className="mb-2 flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft className="h-4 w-4" aria-hidden="true" />{label ?? t("settingsPage.title")}
    </Link>
  );
}
