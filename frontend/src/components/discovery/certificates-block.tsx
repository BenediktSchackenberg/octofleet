"use client";

import { useState } from "react";
import { Trash2 } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { formatDate } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { FormField } from "@/components/ui/form-field";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { SUBHEADING } from "./accounts-block";
import { EXAMPLES } from "./examples";
import { LoadedList, type Loaded } from "./loaded";
import { AddButton } from "./add-button";
import { More } from "./settings-layout";
import { BusyButton } from "@/components/ui/busy-button";

export type TrustedCertificate = { id: string; kind: "ca" | "server"; subject: string; issuer: string; names: string[];
  notAfter: string; fingerprint: string; expiring: boolean };

/** Docs: step 3, the choice between an own PKI (recommended), pinned self-signed certificates and a public CA */
const STEP3_DOCS = "https://github.com/BenediktSchackenberg/octofleet/blob/main/docs/discovery/ldaps.md";

/** The day Octofleet starts warning (amber, the alert): 30 days before expiry, as discovery_trust.EXPIRY_WARNING_DAYS */
const warnsFrom = (iso: string) => new Date(new Date(iso).getTime() - 30 * 86_400_000).toISOString();

const daysLeft = (iso: string) => Math.max(0, Math.ceil((new Date(iso).getTime() - Date.now()) / 86_400_000));

/** A SHA-256 fingerprint as colon pairs, the form `openssl x509 -fingerprint -sha256` prints */
export const fingerprintText = (hex: string) => hex.toUpperCase().match(/../g)?.join(":") ?? hex;

/**
 * Settings -> Discovery -> Active Directory -> Trusted certificates, between the read accounts and the sources:
 * the certificates LDAPS trusts besides the public CAs - the internal CA (AD CS) the DCs' certificates chain to, or
 * in a domain without a CA each DC's self-signed certificate (pinned). Pasted as PEM; the server checks each one
 * and answers what it added (subject, names, issuer, expiry, fingerprint). The host name is still checked. A
 * certificate that expires within 30 days is amber here and in the source's status.
 */
export function CertificatesBlock({ certificates, canEdit, onChanged, bare = false }: {
  certificates: Loaded<TrustedCertificate[]>; canEdit: boolean; onChanged: () => Promise<void>; bare?: boolean;
}) {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  const [pem, setPem] = useState("");
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const [formOpen, setFormOpen] = useState(false);

  const add = async () => {
    const answer = await apiClient.richPost<{ added: TrustedCertificate[]; alreadyTrusted: number }>(
      "/discovery/trusted-certificates", { pem }, { showErrorToast: false });
    if (!answer.ok || !answer.data) { setResult({ ok: false, text: answer.error ?? "" }); return; }
    const added = answer.data.added.map((c) => c.kind === "server"
      ? d("certificatePinned", { subject: c.subject, names: c.names.join(", "), date: formatDate(c.notAfter),
        fingerprint: fingerprintText(c.fingerprint) })
      : d("certificateAdded", { subject: c.subject, date: formatDate(c.notAfter), fingerprint: fingerprintText(c.fingerprint) }));
    if (answer.data.alreadyTrusted) added.push(d("certificateKnown", { count: answer.data.alreadyTrusted }));
    setResult({ ok: true, text: added.join(" ") });
    setPem(""); setFormOpen(false);
    await onChanged();
  };
  const remove = async (certificate: TrustedCertificate) => {
    if (!(await confirm({ title: d("confirmDeleteCertificate", { subject: certificate.subject }), confirmLabel: t("common.delete"),
      tone: "danger", testId: "discovery-certificate-delete-confirm" }))) return;
    if (await apiClient.delete(`/discovery/trusted-certificates/${certificate.id}`)) await onChanged();
  };

  return (
    <div data-testid="discovery-certificates">
      {dialog}
      {!bare && <h3 className={SUBHEADING}>{d("certificates")}</h3>}
      <p className="mb-2 max-w-[90ch] text-sm text-muted-foreground">{d("certificatesNote")}</p>
      {/* the three cases behind "More": the table first */}
      <More className="mb-4">
        <ul className="max-w-[90ch] list-disc space-y-0.5 pl-5 text-sm text-muted-foreground" data-testid="discovery-certificate-cases">
          <li>{d("caseInternal")}</li><li>{d("caseNone")}</li><li>{d("casePublic")}</li>
        </ul>
        <p className="mt-1 text-sm"><a href={STEP3_DOCS} target="_blank" rel="noreferrer"
          className="text-primary underline-offset-2 hover:underline" data-testid="discovery-certificate-cases-docs">{d("casesDocs")}</a></p>
      </More>
      <LoadedList list={certificates} empty={d("noCertificates")} testId="discovery-certificates">{(items) => (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{d("type")}</TableHead><TableHead>{d("subject")}</TableHead><TableHead>{d("certificateNames")}</TableHead>
            <TableHead>{d("validUntil")}</TableHead><TableHead>{d("fingerprint")}</TableHead>
            <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map((certificate) => (
              <TableRow key={certificate.id} data-testid={`discovery-certificate-${certificate.id}`}>
                <TableCell>{certificate.kind === "server" ? d("kindPinned") : d("kindCa")}</TableCell>
                <TableCell className="max-w-80 truncate font-medium" title={`${certificate.subject} - ${d("issuer")}: ${certificate.issuer}`}>
                  {certificate.subject}</TableCell>
                <TableCell className="max-w-64 truncate font-mono text-xs" title={certificate.names.join(", ")}>
                  {certificate.names.join(", ") || <span className="text-muted-foreground">-</span>}</TableCell>
                <TableCell>{formatDate(certificate.notAfter)}
                  <div className="text-xs text-muted-foreground" data-testid="discovery-certificate-warns-from">
                    {d("warnsFrom", { date: formatDate(warnsFrom(certificate.notAfter)) })}</div>
                  {certificate.expiring && <div className="text-xs" data-testid="discovery-certificate-expiring">
                    <StateText tone="warn">{d("expiresInDays", { days: daysLeft(certificate.notAfter) })}</StateText></div>}
                </TableCell>
                <TableCell className="max-w-56 truncate font-mono text-xs" title={fingerprintText(certificate.fingerprint)}>
                  {fingerprintText(certificate.fingerprint)}</TableCell>
                <TableCell className="text-right">
                  {canEdit && <BusyButton size="sm" variant="ghost" className="text-red-600 dark:text-red-500"
                    onAction={() => remove(certificate)} aria-label={d("deleteNamed", { name: certificate.subject })}>
                    <Trash2 aria-hidden="true" /></BusyButton>}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}</LoadedList>
      {canEdit && !formOpen && <AddButton label={d("addCertificate")} onClick={() => setFormOpen(true)} testId="discovery-certificate-add" />}
      {result && !formOpen && <p role={result.ok ? "status" : "alert"} className="mt-2 text-sm" data-testid="discovery-certificate-result">
        <StateText tone={result.ok ? "good" : "bad"}>{result.text}</StateText></p>}
      {canEdit && formOpen && (
        <div className="mt-6 space-y-4" data-testid="discovery-certificate-form">
          <h4 className="text-sm font-medium">{d("addCertificate")}</h4>
          <FormField label={d("certificatePem")} htmlFor="discovery-certificate-pem" help={d("certificatePemHelp")}
            className="max-w-2xl">
            <Textarea id="discovery-certificate-pem" rows={5} value={pem} placeholder={EXAMPLES.pem}
              className="font-mono text-xs" onChange={(e) => setPem(e.target.value)} />
          </FormField>
          <div className="flex gap-2">
            <BusyButton disabled={!pem.trim()} onAction={() => add()}>{d("addCertificate")}</BusyButton>
            <Button variant="outline" onClick={() => { setFormOpen(false); setResult(null); }}>{t("common.cancel")}</Button>
          </div>
          {result && <p role={result.ok ? "status" : "alert"} className="text-sm" data-testid="discovery-certificate-result">
            <StateText tone={result.ok ? "good" : "bad"}>{result.text}</StateText></p>}
        </div>
      )}
    </div>
  );
}
