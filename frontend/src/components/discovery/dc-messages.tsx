"use client";

import { useI18n } from "@/lib/i18n-context";
import { StateText } from "@/components/ui/facts";

/** A DC a scan or Preview skipped (it failed before another answered) or found unusable, with the reason in words */
export type SkippedDc = { dc: string; reason: string };

/**
 * The DCs a scan or Preview skipped, each with its reason in words (amber: the scan still worked, another DC answered).
 * A DC without an LDAPS certificate gets the link to the docs on giving a DC one (or a self-signed certificate).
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
          <span className="text-muted-foreground">{item.reason}</span><NoCaDocsLink text={item.reason} />
          <LdapsDocsLink text={item.reason} /></li>
      ))}
    </ul>
  );
}

/** Docs: LDAPS on the domain controllers - the fix for a DC that has no LDAPS certificate (it closes the TLS handshake) */
export const LDAPS_DOCS = "https://github.com/BenediktSchackenberg/octofleet/blob/main/docs/agentless-discovery.md#step-3-ldaps-on-the-domain-controllers";

/** After the reason of a DC without an LDAPS certificate: the link to the docs that say how a DC gets one */
export function LdapsDocsLink({ text }: { text: string | null | undefined }) {
  const { t } = useI18n();
  if (!text?.includes("closed the TLS handshake")) return null; // i18n-ignore: matches the backend's message (discovery_trust.diagnose_tls)
  return (
    <> <a href={LDAPS_DOCS} target="_blank" rel="noreferrer" className="text-primary underline-offset-2 hover:underline"
      data-testid="discovery-ldaps-docs">{t("discovery.ldapsDocs")}</a></>
  );
}

/** Docs section (c) of LDAPS setup: a self-signed certificate per DC, pinned (the way without a CA) */
export const NO_CA_DOCS = "https://github.com/BenediktSchackenberg/octofleet/blob/main/docs/discovery/ldaps.md#c-no-ca-a-self-signed-certificate-per-dc";

/** After a message that names the no-CA way (a DC without an LDAPS certificate): the link to its docs section */
export function NoCaDocsLink({ text }: { text: string | null | undefined }) {
  const { t } = useI18n();
  if (!text?.includes("self-signed certificate on the DC")) return null; // i18n-ignore: matches the backend's message
  return (
    <> <a href={NO_CA_DOCS} target="_blank" rel="noreferrer" className="text-primary underline-offset-2 hover:underline"
      data-testid="discovery-no-ca-docs">{t("discovery.noCaDocs")}</a></>
  );
}
