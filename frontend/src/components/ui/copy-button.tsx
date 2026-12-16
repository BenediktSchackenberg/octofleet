"use client";

import { useRef, useState, type RefObject } from "react";
import { Copy } from "lucide-react";
import { copyText } from "@/lib/clipboard";
import { useI18n } from "@/lib/i18n-context";
import { Button } from "@/components/ui/button";
import { StateText } from "@/components/ui/facts";

/** Selects the text of a box (an input, a textarea or any element), so Ctrl+C copies it after a failed copy */
export function selectText(element: HTMLElement | null) {
  if (!element) return;
  if (element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement) { element.focus(); element.select(); return; }
  const range = document.createRange();
  range.selectNodeContents(element);
  const selection = window.getSelection();
  selection?.removeAllRanges();
  selection?.addRange(range);
}

/**
 * Copying with an answer: "copied" for a moment on success; on failure "failed" stays and the text of `box` is
 * selected for Ctrl+C (`box`: a ref, or the element's id). Uses copyText (navigator.clipboard where it exists, else execCommand: plain HTTP has no
 * navigator.clipboard).
 */
export function useCopy(box?: RefObject<HTMLElement | null> | string) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const copy = async (text: string) => {
    if (timer.current) clearTimeout(timer.current);
    if (await copyText(text)) {
      setState("copied");
      timer.current = setTimeout(() => setState("idle"), 2000);
      return true;
    }
    setState("failed");
    selectText(typeof box === "string" ? document.getElementById(box) : box?.current ?? null);
    return false;
  };
  return { state, copy };
}

/** A Copy button that says "Copied", or on failure "Copy failed - select the text and press Ctrl+C" (text selected) */
export function CopyButton({ text, box, label, ariaLabel, testId, className }: {
  text: string; box?: RefObject<HTMLElement | null> | string; label?: string; ariaLabel?: string; testId?: string; className?: string;
}) {
  const { t } = useI18n();
  const { state, copy } = useCopy(box);
  return (
    <span className={`inline-flex flex-wrap items-center gap-2 ${className ?? ""}`}>
      <Button type="button" size="sm" variant="outline" onClick={() => void copy(text)} aria-label={ariaLabel} data-testid={testId}>
        <Copy aria-hidden="true" />{state === "copied" ? t("common.copied") : label ?? t("common.copy")}</Button>
      {state === "failed" && <span role="alert" className="text-xs font-normal" data-testid={testId ? `${testId}-failed` : undefined}>
        <StateText tone="bad">{t("common.copyFailed")}</StateText></span>}
    </span>
  );
}
