"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ArrowLeft, Download, Loader2, Save } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";
import { Section } from "@/components/ui/facts";

/** The settings by section; texts are in the locales (provisioningSettings.sections / .fields) */
type Field = { key: string; placeholder?: string; type?: string; label?: string; help?: string };
const sections: { key: string; fields: Field[] }[] = [
  { key: "network", fields: [
    { key: "pxe_server_url", placeholder: "http://pxe.example.net:9080", type: "url" }, // i18n-ignore: example URL/host/path
    { key: "api_server_url", placeholder: "https://octofleet.example.net", type: "url" }, // i18n-ignore: example URL/host/path
    { key: "api_upstream_url", placeholder: "http://backend:8080", type: "url" }, // i18n-ignore: example URL/host/path
    { key: "dns_servers", placeholder: "10.20.0.10, 10.20.0.11" },
    { key: "http_port", type: "number" },
    { key: "pxe_interface", placeholder: "eth0" }, // i18n-ignore: example URL/host/path
    { key: "proxy_dhcp_subnet", placeholder: "10.20.0.0" },
  ] },
  { key: "nfs", fields: [
    { key: "nfs_server", placeholder: "nfs.example.net" }, // i18n-ignore: example URL/host/path
    { key: "nfs_export_path", placeholder: "/exports/ubuntu-{version}" }, // i18n-ignore: example URL/host/path
    // the SSH keys field came with the provisioning security fix; its texts are provisioningSecurity.*
    { key: "ubuntu_ssh_authorized_keys", type: "textarea", label: "provisioningSecurity.sshKeysLabel", help: "provisioningSecurity.sshKeysHelp", placeholder: "ssh-ed25519 AAAA... admin@example.net" }, // i18n-ignore: SSH key example, i18n keys
  ] },
  { key: "smb", fields: [{ key: "smb_images_share" }, { key: "smb_install_share" }] },
  { key: "vms", fields: [{ key: "hyperv_storage_path" }, { key: "kvm_storage_path" }] },
  { key: "paths", fields: [
    { key: "iso_path" }, { key: "images_path" }, { key: "answers_path" }, { key: "boot_path" }, { key: "drivers_path" },
    { key: "scripts_path" }, { key: "tftp_root" }, { key: "windows_install_path" }, { key: "mount_base" }, { key: "iso_manager_script" },
  ] },
];

type Configuration = Record<string, string | number | string[]>;
type Form = Record<string, string>;
const toForm = (config: Configuration): Form => Object.fromEntries(
  Object.entries(config).map(([key, value]) => [key, Array.isArray(value) ? value.join(key === "ubuntu_ssh_authorized_keys" ? "\n" : ", ") : String(value)])
);

function errorText(error: unknown, fallback: string): string {
  if (Array.isArray(error)) {
    return error.map(item => typeof item?.msg === "string" ? item.msg : String(item)).join("; ");
  }
  return typeof error === "string" && error ? error : fallback;
}

export default function ProvisioningSettingsPage() {
  const { hasPermission } = useAuth();
  const { t } = useI18n();
  const p = (key: string, vars?: Record<string, string | number>) => t(`provisioningSettings.${key}`, vars);
  const canRead = hasPermission("settings:read");
  const canWrite = hasPermission("settings:write");
  const [form, setForm] = useState<Form | null>(null);
  const [saved, setSaved] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [exportFile, setExportFile] = useState<{ filename: string; content: string; url: string } | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [reload, setReload] = useState(0);
  const dirty = form !== null && JSON.stringify(form) !== saved;

  useEffect(() => () => { if (exportFile) URL.revokeObjectURL(exportFile.url); }, [exportFile]);

  useEffect(() => {
    if (!canRead) return;
    let active = true;
    apiClient.richGet<Configuration>("/provisioning/config", { showErrorToast: false }).then(result => {
      if (!active) return;
      if (result.ok && result.data) {
        const next = toForm(result.data);
        setForm(next);
        setSaved(JSON.stringify(next));
        setError("");
      } else {
        setError(errorText(result.error, p("loadError")));
      }
      setLoading(false);
    });
    return () => { active = false; };
  }, [canRead, reload]);

  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (!form) return;
    setSaving(true);
    setExportFile(null);
    setError("");
    setMessage("");
    const payload = { ...form, http_port: Number(form.http_port), dns_servers: form.dns_servers.split(",").map(v => v.trim()).filter(Boolean),
      ubuntu_ssh_authorized_keys: form.ubuntu_ssh_authorized_keys.split("\n").map(v => v.trim()).filter(Boolean) };
    const result = await apiClient.request<Configuration>("/provisioning/config", {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload), showErrorToast: false,
    });
    if (result.ok && result.data) {
      const next = toForm(result.data);
      setForm(next);
      setSaved(JSON.stringify(next));
      setMessage(p("saved"));
    } else {
      setError(errorText(result.error, p("saveError")));
    }
    setSaving(false);
  }

  async function download(kind: "pxe" | "winpe") {
    setExporting(true);
    setError("");
    const endpoint = kind === "winpe" ? "/provisioning/config/export/winpe" : "/provisioning/config/export";
    const result = await apiClient.richGet<{ filename: string; content: string }>(endpoint, { showErrorToast: false });
    if (result.ok && result.data) {
      const url = URL.createObjectURL(new Blob([result.data.content], { type: "text/plain;charset=utf-8" }));
      setExportFile({ ...result.data, url });
    } else setError(errorText(result.error, p("exportError")));
    setExporting(false);
  }

  if (!canRead) return <p className="p-6 text-sm text-muted-foreground">{p("noPermission")}</p>;

  const FIELD = "w-full rounded-md border bg-background px-3 py-2 text-sm";
  return (
    <div className="p-6 space-y-10">
      <div className="space-y-2">
        <Link href="/settings" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="h-4 w-4" aria-hidden="true" />{p("back")}</Link>
        <PageHeader title={p("title")} description={p("description")} />
      </div>
      {error && <p role="alert" className="text-sm text-red-500">{error}</p>}
      {message && <p role="status" className="text-sm text-green-600 dark:text-green-500">{message}</p>}
      {loading ? <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />{p("loading")}</p> : !form ? (
        <Button variant="outline" size="sm" onClick={() => { setLoading(true); setReload(value => value + 1); }}>{p("retry")}</Button>
      ) : (
        <form onSubmit={save} className="space-y-14">
          {sections.map(section => (
            <Section key={section.key} title={p(`sections.${section.key}.title`)}>
              <fieldset disabled={!canWrite || saving} className="disabled:opacity-70">
                <legend className="sr-only">{p(`sections.${section.key}.title`)}</legend>
                <p className="mb-5 text-sm text-muted-foreground">{p(`sections.${section.key}.description`)}</p>
                <div className="grid max-w-5xl gap-5 md:grid-cols-2">
                  {section.fields.map(field => (
                    <div key={field.key}>
                      <label htmlFor={field.key} className="mb-1.5 block text-sm font-medium">{field.label ? t(field.label) : p(`fields.${field.key}.label`)}</label>
                      {field.type === "textarea" ? (
                        <textarea id={field.key} value={form[field.key] || ""} placeholder={field.placeholder} rows={4}
                          aria-describedby={`${field.key}-help`} onChange={event => { setForm({ ...form, [field.key]: event.target.value }); setMessage(""); setExportFile(null); }}
                          className={FIELD} />
                      ) : (
                        <input id={field.key} type={field.type || "text"} value={form[field.key] || ""} placeholder={field.placeholder}
                          min={field.type === "number" ? 1 : undefined} max={field.type === "number" ? 65535 : undefined}
                          aria-describedby={`${field.key}-help`} onChange={event => { setForm({ ...form, [field.key]: event.target.value }); setMessage(""); setExportFile(null); }}
                          className={FIELD} />
                      )}
                      <p id={`${field.key}-help`} className="mt-1.5 text-xs text-muted-foreground">{field.help ? t(field.help) : p(`fields.${field.key}.help`)}</p>
                    </div>
                  ))}
                </div>
              </fieldset>
            </Section>
          ))}
          <div className="space-y-4 border-t border-foreground/25 pt-6">
            <div className="flex flex-wrap items-center gap-2">
              <Button type="submit" size="sm" disabled={!canWrite || !dirty || saving}>
                {saving ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Save aria-hidden="true" />}{p("save")}
              </Button>
              <Button type="button" size="sm" variant="outline" onClick={() => void download("pxe")} disabled={!canWrite || dirty || saving || exporting}>
                <Download aria-hidden="true" />{p("exportPxe")}
              </Button>
              <Button type="button" size="sm" variant="outline" onClick={() => void download("winpe")} disabled={!canWrite || dirty || saving || exporting}>
                <Download aria-hidden="true" />{p("exportWinpe")}
              </Button>
              {dirty && <span className="text-sm text-amber-600 dark:text-amber-500">{p("unsaved")}</span>}
            </div>
            {exportFile && <div className="space-y-2 text-sm">
              <p role="status">{p("exported")} <a href={exportFile.url} download={exportFile.filename} className="text-primary underline">{p("download", { file: exportFile.filename })}</a></p>
              <details>
                <summary className="cursor-pointer text-muted-foreground">{p("showContent")}</summary>
                <textarea aria-label={p("exportedContent")} readOnly value={exportFile.content} rows={12} className="mt-2 w-full rounded-md border bg-background p-3 font-mono text-xs" />
              </details>
            </div>}
            <p className="text-sm text-muted-foreground">{p("pxeHint")}</p>
            <p className="text-sm text-muted-foreground">{p("winpeHint")}</p>
          </div>
        </form>
      )}
    </div>
  );
}
