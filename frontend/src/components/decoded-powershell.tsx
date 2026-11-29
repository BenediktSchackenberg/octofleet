"use client";

import { useMemo, useState } from "react";
import { Check, Copy, FileCode2 } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { copyText } from "@/lib/clipboard";
import { decodeUtf16Base64, findEncodedCommand } from "@/lib/powershell";

/**
 * Below a command line with -EncodedCommand: a button that decodes it - only when asked - and then the
 * script with Copy and Hide. Nothing when the command has no encoded PowerShell command.
 */
export function DecodedPowerShell({ command, className = "" }: { command: unknown; className?: string }) {
  const { t } = useI18n();
  // only whether there is something to decode (the switch and a Base64 value); decoded on request
  const encoded = useMemo(() => findEncodedCommand(command), [command]);
  const [open, setOpen] = useState(false);
  const decoded = useMemo(() => (open && encoded ? decodeUtf16Base64(encoded) : null), [open, encoded]);
  const [copied, setCopied] = useState(false);
  if (!encoded) return null;

  if (!open) {
    return (
      <div className={className}>
        <button type="button" onClick={(e) => { e.stopPropagation(); setOpen(true); }} data-testid="decode-powershell"
          title={t("decodedPowerShell.decodeHelp")}
          className="flex items-center gap-1.5 rounded-md border border-amber-500/40 px-2.5 py-1 text-xs text-amber-600 hover:bg-amber-500/10 dark:text-amber-400">
          <FileCode2 className="h-3.5 w-3.5" aria-hidden="true" />{t("decodedPowerShell.decode")}
        </button>
      </div>
    );
  }

  const copy = async () => {
    if (decoded && await copyText(decoded)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    }
  };
  return (
    <div className={`rounded-md border border-amber-500/40 bg-amber-500/5 p-3 ${className}`} data-testid="decoded-powershell">
      <div className="mb-2 flex items-center justify-between gap-3">
        <span className="text-xs font-medium text-amber-600 dark:text-amber-400">{t("decodedPowerShell.title")}</span>
        <span className="flex items-center gap-3 text-xs">
          {decoded && (
            <button type="button" onClick={(e) => { e.stopPropagation(); copy(); }} data-testid="decoded-powershell-copy"
              className="flex items-center gap-1 text-blue-400 hover:underline">
              {copied ? <Check className="h-3.5 w-3.5" aria-hidden="true" /> : <Copy className="h-3.5 w-3.5" aria-hidden="true" />}
              {copied ? t("decodedPowerShell.copied") : t("decodedPowerShell.copy")}
            </button>
          )}
          <button type="button" onClick={(e) => { e.stopPropagation(); setOpen(false); }} data-testid="decoded-powershell-hide"
            className="text-blue-400 hover:underline">{t("decodedPowerShell.hide")}</button>
        </span>
      </div>
      {decoded ? (
        <pre className="max-h-80 overflow-auto whitespace-pre-wrap font-mono text-xs [overflow-wrap:anywhere]">{decoded}</pre>
      ) : (
        <p className="text-sm text-muted-foreground">{t("decodedPowerShell.notText")}</p>
      )}
      <p className="mt-2 text-xs text-muted-foreground">{t("decodedPowerShell.note")}</p>
    </div>
  );
}
