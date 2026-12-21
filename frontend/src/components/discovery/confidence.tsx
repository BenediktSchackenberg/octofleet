"use client";

import { useEffect, useId, useRef, useState } from "react";
import Link from "next/link";
import { useI18n } from "@/lib/i18n-context";

/** The kinds whose name alone says little: a line that writes them out */
export const KIND_HINTS = ["bmc", "cluster", "appliance", "hypervisor", "storage", "computer", "vm"];
export const CONFIDENCE_DOCS = "https://github.com/BenediktSchackenberg/octofleet/blob/main/docs/discovery/classification.md#how-sure-a-kind-is";

export type Deciding = { rule: string; type: string; value: string };

/**
 * The confidence of a row's kind as a button: Enter, Space or a click opens what it means in plain words, the rules
 * that decided this row with their evidence, and "Add rule from this" to correct it. Escape or a click elsewhere
 * closes it and gives the focus back. Not a hover-only tooltip: it must work with the keyboard (docs/UI-STYLE.md).
 */
export function ConfidenceInfo({ kind, confidence, deciding, addRuleHref, toneClass }: {
  kind: string; confidence: string; deciding: Deciding[]; addRuleHref: string | null; toneClass: string;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const [open, setOpen] = useState(false);
  const id = useId();
  const button = useRef<HTMLButtonElement>(null);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (event: MouseEvent) => {
      if (!box.current?.contains(event.target as Node) && !button.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);
  const close = () => { setOpen(false); button.current?.focus(); };

  return (
    <span className="relative inline-block">
      <button ref={button} type="button" aria-expanded={open} aria-controls={id} data-testid="discovered-confidence"
        aria-label={d("confidenceInfo.button", { level: d(`confidence.${confidence}`) })}
        className={`${toneClass} underline decoration-dotted underline-offset-2 hover:decoration-solid focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded-sm`}
        onClick={() => setOpen(!open)} onKeyDown={(e) => { if (e.key === "Escape" && open) { e.preventDefault(); close(); } }}>
        {d(`confidence.${confidence}`)}</button>
      {open && <div ref={box} id={id} role="dialog" aria-label={d("confidenceInfo.title")} data-testid="discovered-confidence-info"
        onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); close(); } }}
        className="absolute left-0 top-full z-30 mt-1 w-80 space-y-2 whitespace-normal rounded-md border bg-popover p-3 text-left text-xs font-normal text-popover-foreground shadow-md">
        <p className="text-sm font-medium">{d(`kinds.${kind}`)}{KIND_HINTS.includes(kind) && <> - {d(`kindHint.${kind}`)}</>}</p>
        <p>{d(`confidenceInfo.${confidence}`)}</p>
        {deciding.length > 0 && <div>
          <p className="font-medium">{d("confidenceInfo.decidedBy")}</p>
          <ul className="ml-4 list-disc space-y-0.5" data-testid="discovered-confidence-rules">
            {deciding.map((item) => <li key={`${item.rule}:${item.type}:${item.value}`}>{item.rule}
              <span className="text-muted-foreground"> - {d(`evidenceType.${item.type}`)}: </span>
              <span className="break-all font-mono">{item.value}</span></li>)}
          </ul>
        </div>}
        {deciding.length === 0 && <p className="text-muted-foreground">{d("confidenceInfo.noRule")}</p>}
        <div className="flex flex-wrap gap-x-3 gap-y-1">
          {addRuleHref && <Link className="underline hover:text-foreground" href={addRuleHref}>{d("addRule")}</Link>}
          <a className="underline hover:text-foreground" href="#discovered-confidence-legend">{d("confidenceInfo.legend")}</a>
          <a className="underline hover:text-foreground" href={CONFIDENCE_DOCS} target="_blank" rel="noreferrer">{d("confidenceInfo.docs")}</a>
        </div>
      </div>}
    </span>
  );
}

/** One collapsed line on the page: what high, medium and low mean */
export function ConfidenceLegend() {
  const { t } = useI18n();
  const d = (key: string) => t(`discovered.confidenceInfo.${key}`);
  return (
    <details id="discovered-confidence-legend" className="text-sm text-muted-foreground" data-testid="discovered-confidence-legend">
      <summary className="cursor-pointer select-none">{d("legendSummary")}</summary>
      <ul className="ml-5 mt-1 list-disc space-y-0.5">
        {["high", "medium", "low"].map((level) => <li key={level}>{d(level)}</li>)}
      </ul>
    </details>
  );
}
