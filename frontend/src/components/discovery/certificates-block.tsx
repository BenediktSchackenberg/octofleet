"use client";

import { useState } from "react";
import { Trash2 } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDate } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { FormField } from "@/components/ui/form-field";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { SUBHEADING } from "./accounts-block";
import { EXAMPLES } from "./examples";
import { LoadedList, type Loaded } from "./loaded";

export type TrustedCertificate = { id: string; subject: string; issuer: string; notAfter: string; fingerprint: string };

/** A SHA-256 fingerprint as colon pairs, the form `openssl x509 -fingerprint -sha256` prints */
export const fingerprintText = (hex: string) => hex.toUpperCase().match(/../g)?.join(":") ?? hex;

/**
 * Settings -> Discovery -> Active Directory -> Trusted certificates, between the read accounts and the sources:
 * the certificates LDAPS trusts besides the public CAs - the internal CA (AD CS) the DCs' certificates chain to.
 * Pasted as PEM; the server checks each one and answers what it added. The host name is still checked.
 */
export function CertificatesBlock({ certificates, canEdit, onChanged }: {
  certificates: Loaded<TrustedCertificate[]>; canEdit: boolean; onChanged: () => Promise<void>;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  const [pem, setPem] = useState("");
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);

  const add = async () => {
    const answer = await apiClient.richPost<{ added: TrustedCertificate[]; alreadyTrusted: number }>(
      "/discovery/trusted-certificates", { pem }, { showErrorToast: false });
    if (!answer.ok || !answer.data) { setResult({ ok: false, text: answer.error ?? "" }); return; }
    const added = answer.data.added.map((c) => d("certificateAdded", { subject: c.subject, date: formatDate(c.notAfter) }));
    if (answer.data.alreadyTrusted) added.push(d("certificateKnown", { count: answer.data.alreadyTrusted }));
    setResult({ ok: true, text: added.join(" ") });
    setPem("");
    await onChanged();
  };
  const remove = async (certificate: TrustedCertificate) => {
    if (!window.confirm(d("confirmDeleteCertificate", { subject: certificate.subject }))) return;
    if (await apiClient.delete(`/discovery/trusted-certificates/${certificate.id}`)) await onChanged();
  };

  return (
    <div data-testid="discovery-certificates">
      <h3 className={SUBHEADING}>{d("certificates")}</h3>
      <p className="mb-4 max-w-4xl text-sm text-muted-foreground">{d("certificatesNote")}</p>
      <LoadedList list={certificates} empty={d("noCertificates")} testId="discovery-certificates">{(items) => (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{d("subject")}</TableHead><TableHead>{d("issuer")}</TableHead>
            <TableHead>{d("validUntil")}</TableHead><TableHead>{d("fingerprint")}</TableHead>
            <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map((certificate) => (
              <TableRow key={certificate.id} data-testid={`discovery-certificate-${certificate.id}`}>
                <TableCell className="max-w-80 truncate font-medium" title={certificate.subject}>{certificate.subject}</TableCell>
                <TableCell className="max-w-64 truncate" title={certificate.issuer}>{certificate.issuer}</TableCell>
                <TableCell>{formatDate(certificate.notAfter)}</TableCell>
                <TableCell className="max-w-56 truncate font-mono text-xs" title={fingerprintText(certificate.fingerprint)}>
                  {fingerprintText(certificate.fingerprint)}</TableCell>
                <TableCell className="text-right">
                  {canEdit && <Button size="sm" variant="ghost" className="text-red-600 dark:text-red-500"
                    onClick={() => void remove(certificate)} aria-label={d("deleteNamed", { name: certificate.subject })}>
                    <Trash2 aria-hidden="true" /></Button>}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}</LoadedList>
      {canEdit && (
        <div className="mt-6 space-y-4" data-testid="discovery-certificate-form">
          <h4 className="text-sm font-medium">{d("addCertificate")}</h4>
          <FormField label={d("certificatePem")} htmlFor="discovery-certificate-pem" help={d("certificatePemHelp")}
            className="max-w-2xl">
            <Textarea id="discovery-certificate-pem" rows={5} value={pem} placeholder={EXAMPLES.pem}
              className="font-mono text-xs" onChange={(e) => setPem(e.target.value)} />
          </FormField>
          <Button disabled={!pem.trim()} onClick={() => void add()}>{d("addCertificate")}</Button>
          {result && <p role={result.ok ? "status" : "alert"} className="text-sm" data-testid="discovery-certificate-result">
            <StateText tone={result.ok ? "good" : "bad"}>{result.text}</StateText></p>}
        </div>
      )}
    </div>
  );
}
