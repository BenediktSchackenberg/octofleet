'use client';
import { AlertCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n-context";

/** What an error boundary (app/error.tsx, app/nodes/error.tsx) shows: the reason and a retry, in the user's language. */
export function ErrorFallback({ error, reset }: { error: Error; reset: () => void }) {
  const { t } = useI18n();
  return (
    <div role="alert" className="flex min-h-[50vh] flex-col items-center justify-center gap-4">
      <div className="flex items-center gap-2 text-lg font-semibold text-destructive">
        <AlertCircle className="size-5" aria-hidden="true" />
        {t("errorPage.title")}
      </div>
      {error.message && <p className="max-w-md text-center text-sm text-muted-foreground">{error.message}</p>}
      <Button onClick={reset}>{t("errorPage.retry")}</Button>
    </div>
  );
}
