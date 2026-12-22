"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect } from "react";
import { FileQuestion } from "lucide-react";
import { Button } from "@/components/ui/button";
import { forgetPage } from "@/hooks/useRecentlyOpened";
import { useI18n } from "@/lib/i18n-context";

/** An address without a page: says so in the user's language and keeps it out of "Recently opened". */
export default function NotFound() {
  const { t } = useI18n();
  const pathname = usePathname();

  useEffect(() => {
    if (pathname) forgetPage(pathname);
  }, [pathname]);

  return (
    <div className="flex min-h-[50vh] flex-col items-center justify-center gap-4 p-6" data-testid="not-found">
      <h1 className="flex items-center gap-2 text-lg font-semibold">
        <FileQuestion className="size-5" aria-hidden="true" />
        {t("notFoundPage.title")}
      </h1>
      <p className="max-w-md text-center text-sm text-muted-foreground">{t("notFoundPage.text")}</p>
      <Button asChild variant="outline"><Link href="/">{t("notFoundPage.dashboard")}</Link></Button>
    </div>
  );
}
