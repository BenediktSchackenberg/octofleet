"use client";

import { useMemo, useState } from "react";
import { Check, Copy } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { copyText } from "@/lib/clipboard";
import { encodedPowerShell } from "@/lib/powershell";

/** Below a command line: its -EncodedCommand decoded, with Copy. Shows nothing when there is none. */
export function DecodedPowerShell({ command, className = "" }: { command: unknown; className?: string }) {
  const { t } = useI18n();
  const decoded = useMemo(() => encodedPowerShell(command), [command]);
  const [copied, setCopied] = useState(false);
  if (!decoded) return null;
  const copy = async () => {
    if (await copyText(decoded)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    }
  };
  return (
    <div className={`rounded-md border border-amber-500/40 bg-amber-500/5 p-3 ${className}`} data-testid="decoded-powershell">
      <div className="mb-2 flex items-center justify-between gap-3">
        <span className="text-xs font-medium text-amber-600 dark:text-amber-400">{t("decodedPowerShell.title")}</span>
        <button type="button" onClick={(e) => { e.stopPropagation(); copy(); }} data-testid="decoded-powershell-copy"
          className="flex items-center gap-1 text-xs text-blue-400 hover:underline">
          {copied ? <Check className="h-3.5 w-3.5" aria-hidden="true" /> : <Copy className="h-3.5 w-3.5" aria-hidden="true" />}
          {copied ? t("decodedPowerShell.copied") : t("decodedPowerShell.copy")}
        </button>
      </div>
      <pre className="max-h-80 overflow-auto whitespace-pre-wrap font-mono text-xs [overflow-wrap:anywhere]">{decoded}</pre>
      <p className="mt-2 text-xs text-muted-foreground">{t("decodedPowerShell.note")}</p>
    </div>
  );
}
