"use client";

import { useI18n } from "@/lib/i18n-context";
import { StateText } from "@/components/ui/facts";
import { HowToLinks, type HowToLink } from "@/components/ui/how-to-links";

/** A DC a scan or Preview skipped (it failed before another answered) or found unusable, with the reason in words */
export type SkippedDc = { dc: string; reason: string };

/**
 * The DCs a scan or Preview skipped, each with its reason in words (amber: the scan still worked, another DC answered).
 * A DC without an LDAPS certificate gets the links to the docs on giving a DC one (or a self-signed certificate), below its reason.
 */
export function SkippedDcs({ skipped, testId, size = "text-xs" }: { skipped?: SkippedDc[]; testId: string;
  /** the type size: small under a Preview, the table's size on a line of its own under a source's row */
  size?: "text-xs" | "text-sm" }) {
  const { t } = useI18n();
  if (!skipped?.length) return null;
  return (
    <ul className={`mt-1 space-y-0.5 whitespace-normal font-sans ${size}`} data-testid={testId}>
      {skipped.map((item) => (
        <li key={item.dc}><StateText tone="warn">{t("discovery.skippedDc", { dc: item.dc })}</StateText>{" "}
          <span className="text-muted-foreground">{item.reason}</span>
          <DcHowTo text={item.reason} /></li>
      ))}
    </ul>
  );
}

/** Docs: LDAPS on the domain controllers - the fix for a DC that has no LDAPS certificate (it closes the TLS handshake) */
export const LDAPS_DOCS = "https://github.com/BenediktSchackenberg/octofleet/blob/main/docs/discovery/ldaps.md";

/** Docs section (c) of LDAPS setup: a self-signed certificate per DC, pinned (the way without a CA) */
export const NO_CA_DOCS = "https://github.com/BenediktSchackenberg/octofleet/blob/main/docs/discovery/ldaps.md#c-no-ca-a-self-signed-certificate-per-dc";

/**
 * The help links for a DC's message, on a line of their own below it (HowToLinks): the no-CA way when the message
 * names it, LDAPS on the DC when the DC has no LDAPS certificate (it closed the TLS handshake). Nothing otherwise.
 */
export function DcHowTo({ text }: { text: string | null | undefined }) {
  const { t } = useI18n();
  const links: HowToLink[] = [];
  if (text?.includes("self-signed certificate on the DC")) { // i18n-ignore: matches the backend's message (discovery_trust.NO_CA_HINT)
    links.push({ href: NO_CA_DOCS, label: t("discovery.noCaHowTo"), testId: "discovery-no-ca-docs" });
  }
  if (text?.includes("closed the TLS handshake")) { // i18n-ignore: matches the backend's message (discovery_trust.diagnose_tls)
    links.push({ href: LDAPS_DOCS, label: t("discovery.ldapsHowTo"), testId: "discovery-ldaps-docs" });
  }
  return <HowToLinks links={links} testId="discovery-dc-how-to" />;
}
