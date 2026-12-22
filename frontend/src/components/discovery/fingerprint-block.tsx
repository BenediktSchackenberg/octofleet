"use client";

import { useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { StateText } from "@/components/ui/facts";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { type Loaded } from "@/components/discovery/loaded";
import { SUBHEADING } from "@/components/discovery/accounts-block";
import { AddButton } from "./add-button";
import { More } from "./settings-layout";
import { EXAMPLES } from "@/components/discovery/examples";
import { BusyButton } from "@/components/ui/busy-button";

type Translate = (key: string, vars?: Record<string, string | number>) => string;
type Method = { status: string; reason?: string; title?: string; server?: string; subject?: string; issuer?: string;
  vendor?: string; product?: string; sysDescr?: string; sysName?: string; ipmi?: boolean };
export type Fingerprint = { openPorts?: string[]; methods?: Record<string, Method> };
type Port = { port: number; proto: "tcp" | "udp" };
export type FingerprintSettings = { enabled: boolean; ports: Port[]; rate: number; http: boolean; tls: boolean;
  snmp: { configured: boolean; version: string | null }; defaultPorts: Port[] };

const AUTH_PROTOCOLS = [["sha", "SHA-1"], ["sha256", "SHA-256"]]; // i18n-ignore: protocol names
const portText = (p: Port) => `${p.port}/${p.proto}`;

/** What fingerprinting found on a row, one line per method; a method that failed says why */
export function fingerprintLines(t: Translate, fp: Fingerprint): string[] {
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.fingerprint.${key}`, vars);
  const lines: string[] = [];
  if (fp.openPorts?.length) lines.push(d("ports", { ports: fp.openPorts.join(", ") }));
  const m = fp.methods ?? {};
  for (const name of ["https", "http"]) {
    if (m[name]?.status === "ok" && (m[name].title || m[name].server)) {
      lines.push(d("page", { scheme: name.toUpperCase(), title: m[name].title ?? "-", server: m[name].server ?? "-" }));
    }
  }
  if (m.tls?.status === "ok") lines.push(d("certificate", { subject: m.tls.subject || "-", issuer: m.tls.issuer || "-" }));
  if (m.redfish?.status === "ok") lines.push(d("redfish", { vendor: [m.redfish.vendor, m.redfish.product].filter(Boolean).join(" ") || "-" }));
  if (m.ipmi?.status === "ok") lines.push(m.ipmi.ipmi ? d("ipmi") : d("rmcp"));
  if (m.snmp?.status === "ok") lines.push(d("snmp", { descr: m.snmp.sysDescr ?? "-", name: m.snmp.sysName ?? "-" }));
  for (const [name, method] of Object.entries(m)) {
    if (!["ok", "none", "closed"].includes(method.status) && !(name === "ipmi" && method.status === "timeout")) {
      lines.push(d("failed", { method: d(`method.${name}`), reason: method.reason ?? method.status }));
    }
  }
  return lines;
}

/**
 * Settings -> Discovery -> Active subnet probe -> Fingerprinting: off by default; the port list, the rate, HTTP and
 * TLS, and the read-only SNMP account (stored encrypted, never shown again).
 */
export function FingerprintBlock({ settings, canEdit, onChanged, bare = false }: {
  settings: Loaded<FingerprintSettings>; canEdit: boolean; onChanged: () => void | Promise<void>; bare?: boolean;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.fingerprint.${key}`, vars);
  const [draft, setDraft] = useState<FingerprintSettings | null>(settings.data);
  const [newPort, setNewPort] = useState("");
  const [portOpen, setPortOpen] = useState(false);
  const [snmpVersion, setSnmpVersion] = useState("2c");
  const [community, setCommunity] = useState("");
  const [user, setUser] = useState("");
  const [authPassword, setAuthPassword] = useState("");
  const [privPassword, setPrivPassword] = useState("");
  const [auth, setAuth] = useState("sha");
  // the form starts from what is stored, and again after every save (adjusted while rendering, not in an effect)
  const [stored, setStored] = useState(settings.data);
  if (settings.data !== stored) {
    setStored(settings.data);
    setDraft(settings.data);
  }

  if (settings.error !== null) {
    return <p role="alert" className="text-sm"><StateText tone="bad">{t("discovery.loadFailed", { error: settings.error })}</StateText></p>;
  }
  if (draft === null) return <p className="text-sm text-muted-foreground" data-testid="discovery-fingerprint-loading">{t("common.loading")}</p>;

  const addPort = () => {
    const match = /^(\d{1,5})(?:\/(tcp|udp))?$/.exec(newPort.trim().toLowerCase());
    if (!match) return;
    const port: Port = { port: Number(match[1]), proto: (match[2] ?? "tcp") as Port["proto"] };
    if (!draft.ports.some((p) => portText(p) === portText(port))) setDraft({ ...draft, ports: [...draft.ports, port] });
    setNewPort("");
  };
  const save = async () => {
    if (await apiClient.put("/discovery/fingerprint", { enabled: draft.enabled, ports: draft.ports, rate: draft.rate,
      http: draft.http, tls: draft.tls })) await onChanged();
  };
  const saveSnmp = async () => {
    const body = snmpVersion === "2c" ? { version: "2c", community }
      : { version: "3", user, authPassword, privPassword: privPassword || null, auth };
    if (await apiClient.put("/discovery/fingerprint/snmp", body)) {
      setCommunity(""); setAuthPassword(""); setPrivPassword("");
      await onChanged();
    }
  };
  const removeSnmp = async () => {
    if (await apiClient.delete("/discovery/fingerprint/snmp")) await onChanged();
  };

  return (
    <div className="space-y-4" data-testid="discovery-fingerprint">
      {!bare && <h3 className={SUBHEADING}>{d("title")}</h3>}
      {/* one sentence, the rest behind "More"; the firewall/IDS warning is the page's one callout */}
      <p className="max-w-[90ch] text-sm text-muted-foreground">{d("noteShort")}</p>
      <More><p className="max-w-[90ch] text-sm text-muted-foreground">{d("note")}</p></More>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" disabled={!canEdit} checked={draft.enabled}
          onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })} />{d("enabled")}
      </label>
      <div className="space-y-2">
        <div className="text-sm font-medium">{d("portList")}</div>
        <div className="flex flex-wrap gap-2" data-testid="discovery-fingerprint-ports">
          {draft.ports.map((p) => (
            <span key={portText(p)} className="inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-xs">
              {portText(p)}
              {canEdit && <button type="button" aria-label={d("removePort", { port: portText(p) })} className="text-muted-foreground hover:text-foreground"
                onClick={() => setDraft({ ...draft, ports: draft.ports.filter((x) => portText(x) !== portText(p)) })}>×</button>}
            </span>
          ))}
        </div>
        {canEdit && !portOpen && <div className="flex flex-wrap gap-2">
          <AddButton label={d("addPort")} onClick={() => setPortOpen(true)} testId="discovery-fingerprint-port-add" />
          <Button className="mt-4" size="sm" variant="outline" onClick={() => setDraft({ ...draft, ports: draft.defaultPorts })}>{d("defaults")}</Button>
        </div>}
        {canEdit && portOpen && (
          <div className="flex flex-wrap items-start gap-2">
            <FormField label={d("addPort")} htmlFor="fingerprint-port" help={d("addPortHelp")} className="w-56">
              <Input id="fingerprint-port" value={newPort} placeholder={EXAMPLES.fingerprintPort}
                onChange={(e) => setNewPort(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") addPort(); }} />
            </FormField>
            <Button className="mt-6" variant="outline" disabled={!newPort.trim()} onClick={addPort}>{d("addPortButton")}</Button>
            <Button className="mt-6" variant="ghost" onClick={() => { setPortOpen(false); setNewPort(""); }}>{t("common.cancel")}</Button>
          </div>
        )}
      </div>
      <div className="flex flex-wrap items-start gap-6">
        <FormField label={d("rate")} htmlFor="fingerprint-rate" help={d("rateHelp")} className="w-56">
          <Input id="fingerprint-rate" type="number" min={1} max={1000} disabled={!canEdit} value={draft.rate}
            onChange={(e) => setDraft({ ...draft, rate: Number(e.target.value) || 1 })} />
        </FormField>
        <label className="mt-7 flex items-center gap-2 text-sm"><input type="checkbox" disabled={!canEdit} checked={draft.tls}
          onChange={(e) => setDraft({ ...draft, tls: e.target.checked })} />{d("tls")}</label>
        <label className="mt-7 flex items-center gap-2 text-sm"><input type="checkbox" disabled={!canEdit} checked={draft.http}
          onChange={(e) => setDraft({ ...draft, http: e.target.checked })} />{d("http")}</label>
      </div>
      {canEdit && <BusyButton onAction={() => save()}>{d("save")}</BusyButton>}

      <div className="space-y-3 pt-2" data-testid="discovery-fingerprint-snmp">
        <div className="text-sm font-medium">{d("snmpTitle")}</div>
        <p className="max-w-4xl text-sm text-muted-foreground">{d("snmpNote")}</p>
        <p className="text-sm" data-testid="discovery-fingerprint-snmp-state">
          {draft.snmp.configured ? d("snmpConfigured", { version: draft.snmp.version ?? "-" }) : d("snmpNone")}</p>
        {canEdit && (
          <div className="flex flex-wrap items-start gap-4">
            <FormField label={d("snmpVersion")} htmlFor="fingerprint-snmp-version" className="w-32">
              <select id="fingerprint-snmp-version" className={`${SELECT_FIELD} w-full`} value={snmpVersion} onChange={(e) => setSnmpVersion(e.target.value)}>
                <option value="2c">v2c</option><option value="3">v3</option>
              </select>
            </FormField>
            {snmpVersion === "2c" ? (
              <FormField label={d("community")} htmlFor="fingerprint-community" className="w-56">
                <Input id="fingerprint-community" type="password" autoComplete="off" value={community} onChange={(e) => setCommunity(e.target.value)} />
              </FormField>
            ) : (<>
              <FormField label={d("user")} htmlFor="fingerprint-user" className="w-44">
                <Input id="fingerprint-user" autoComplete="off" value={user} placeholder={EXAMPLES.snmpUser} onChange={(e) => setUser(e.target.value)} />
              </FormField>
              <FormField label={d("auth")} htmlFor="fingerprint-auth" className="w-32">
                <select id="fingerprint-auth" className={`${SELECT_FIELD} w-full`} value={auth} onChange={(e) => setAuth(e.target.value)}>
                  {AUTH_PROTOCOLS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
              </FormField>
              <FormField label={d("authPassword")} htmlFor="fingerprint-auth-password" className="w-48">
                <Input id="fingerprint-auth-password" type="password" autoComplete="new-password" value={authPassword} onChange={(e) => setAuthPassword(e.target.value)} />
              </FormField>
              <FormField label={d("privPassword")} htmlFor="fingerprint-priv-password" help={d("privHelp")} className="w-48">
                <Input id="fingerprint-priv-password" type="password" autoComplete="new-password" value={privPassword} onChange={(e) => setPrivPassword(e.target.value)} />
              </FormField>
            </>)}
            <BusyButton className="mt-6" disabled={snmpVersion === "2c" ? !community : !user || !authPassword} onAction={() => saveSnmp()}>{d("snmpSave")}</BusyButton>
            {draft.snmp.configured && <BusyButton className="mt-6" variant="outline" onAction={() => removeSnmp()}>{d("snmpRemove")}</BusyButton>}
          </div>
        )}
      </div>
    </div>
  );
}
