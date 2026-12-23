"use client";

import { Fragment } from "react";
import { useI18n } from "@/lib/i18n-context";

/** A help link to the docs: a short label (what it explains) and the page it opens */
export type HowToLink = { href: string; label: string; testId?: string };

/**
 * Help links that belong to a text (an error, a result): on a line of their own below it, never inline after it -
 * "How to:" once, short labels separated by " · ", "(docs)" once at the end (docs/UI-STYLE.md, Help links).
 * A label never breaks inside: in a narrow column the line wraps between two links only. A block-level span, so it
 * fits inside a <p> or an <li>; the type size comes from the parent. Nothing without links.
 */
export function HowToLinks({ links, testId = "how-to-links", className = "" }: {
  links: HowToLink[]; testId?: string; className?: string }) {
  const { t } = useI18n();
  if (!links.length) return null;
  return (
    <span className={`mt-0.5 block ${className}`.trim()} data-testid={testId}>
      <span className="text-muted-foreground">{t("common.howTo")}</span>{" "}
      {links.map((link, i) => (
        <Fragment key={link.href}>
          {i > 0 && <span className="text-muted-foreground" aria-hidden="true">{" · "}</span>}
          <a href={link.href} target="_blank" rel="noreferrer" className="whitespace-nowrap text-primary underline-offset-2 hover:underline"
            data-testid={link.testId}>{link.label}</a>
        </Fragment>
      ))}
      {" "}<span className="text-muted-foreground">{t("common.docsSuffix")}</span>
    </span>
  );
}
