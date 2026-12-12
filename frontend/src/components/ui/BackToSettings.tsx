"use client";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";

/** The same back link on every page that is opened from Settings: "<- Settings" above the title. */
export function BackToSettings() {
  const { t } = useI18n();
  return (
    <Link href="/settings" className="mb-2 flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft className="h-4 w-4" aria-hidden="true" />{t("settingsPage.title")}
    </Link>
  );
}
