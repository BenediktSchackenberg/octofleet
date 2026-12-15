"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { Clock } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";

/** Add a maintenance window for one node, the form open (Settings -> Maintenance windows) */
export function addWindowHref(nodeId?: string | null): string {
  return nodeId ? `/settings/maintenance-windows?new=1&target=node&id=${encodeURIComponent(nodeId)}` : "/settings/maintenance-windows?new=1";
}

/** An Auto-Fix job that waits for a maintenance window (GET /remediation/jobs `window_wait`): "none applies to this
 *  node" (warning tone, it would wait forever) with a link to add one, or "waits for the node's next window". */
export function AutoFixWindowLine({ wait, nodeId }: { wait?: string | null; nodeId?: string | null }) {
  const { t } = useI18n();
  if (wait === "no_window") {
    return (
      <span className="mt-0.5 flex items-start gap-1 whitespace-normal text-xs font-medium text-amber-700 dark:text-amber-400"
        role="status" data-testid="autofix-no-window">
        <Clock className="mt-px size-3.5 shrink-0" aria-hidden="true" />
        <span>{t("autoFixWindow.none")} - <Link href={addWindowHref(nodeId)} className="underline hover:no-underline">
          {t("autoFixWindow.add")}</Link></span>
      </span>
    );
  }
  if (wait === "next_window") {
    return <span className="block whitespace-normal text-xs text-muted-foreground" data-testid="autofix-next-window">{t("autoFixWindow.next")}</span>;
  }
  return null;
}

interface WindowCheck { matching_nodes: number; without_window: number; examples: string[] }

/**
 * The rule editor with "Only during maintenance windows": how many of the nodes the rule matches now have no
 * maintenance window - their jobs would wait until one is added (GET /remediation/rules/window-check, debounced).
 */
export function RuleWindowCheck({ minSeverity, pattern }: { minSeverity: string; pattern: string }) {
  const { t } = useI18n();
  const [check, setCheck] = useState<WindowCheck | null>(null);
  useEffect(() => {
    let live = true;
    const timer = setTimeout(() => {
      const query = new URLSearchParams({ min_severity: minSeverity });
      if (pattern.trim()) query.set("software_pattern", pattern.trim());
      apiClient.get<WindowCheck>(`/remediation/rules/window-check?${query}`, { showErrorToast: false })
        .then((r) => { if (live) setCheck(r ?? null); })
        .catch(() => { if (live) setCheck(null); });
    }, 400);
    return () => { live = false; clearTimeout(timer); };
  }, [minSeverity, pattern]);
  if (!check || !check.without_window) return null;
  const all = check.without_window === check.matching_nodes;
  return (
    <p className="flex items-start gap-1 text-xs font-medium text-amber-700 dark:text-amber-400" role="status" data-testid="rule-no-window">
      <Clock className="mt-px size-3.5 shrink-0" aria-hidden="true" />
      <span>
        {all ? t("autoFixWindow.ruleNone", { count: check.matching_nodes })
          : t("autoFixWindow.ruleSome", { count: check.without_window, total: check.matching_nodes })}
        {check.examples.length > 0 && <> ({check.examples.join(", ")}{check.without_window > check.examples.length ? ", ..." : ""})</>}
        {" - "}<Link href={addWindowHref()} className="underline hover:no-underline">{t("autoFixWindow.add")}</Link>
      </span>
    </p>
  );
}
