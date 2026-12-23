"use client";

import { useState, useEffect, type ReactNode } from "react";
import { toast } from "sonner";
import { apiClient } from "@/lib/api-client";
import { API_BASE } from "@/lib/api-config";
import { copyText } from "@/lib/clipboard";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import Link from "next/link";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogTrigger } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Download, Copy, Check, Terminal, FileJson, Monitor, Eye, EyeOff, Package, AlertTriangle } from "lucide-react";
import { BusyButton } from "@/components/ui/busy-button";

interface OnboardingData {
  command: string;
  apiUrl: string;
  apiKey: string;
}

interface IssuedToken { token: string; installCommand: string; linuxCommand: string }

interface OnboardingDialogProps {
  trigger?: React.ReactNode;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}

const WINDOWS_CONFIG_PATH = "C:\\ProgramData\\Octofleet\\service-config.json";
const WINDOWS_RESTART_COMMAND = "Restart-Service OctofleetNodeAgent";
const KEY_MASK = "••••••••••••";
const GITHUB_RELEASES = "https://github.com/BenediktSchackenberg/octofleet/releases/latest";
const MSI_README = "https://github.com/BenediktSchackenberg/octofleet/blob/main/installer/README.md#deployment";
const MSI_LOG = "C:\\Windows\\Temp\\octofleet-install.log";
const MSI_PLACEHOLDER = "OctofleetAgent-vX.Y.Z.msi";
const SHA256_HEX = /^[0-9A-Fa-f]{64}$/;

/** The MSI this server serves (GET /agent/releases/latest?package=msi, GitHub releases format). */
interface MsiRelease {
  name: string;
  version: string;
  sha256: string | null;
}

interface ReleaseAsset {
  name: string;
}

/** Quotes a property value for msiexec: only when needed (space or quote), a quote inside doubled. */
function msiQuote(value: string): string {
  return /[\s"]/.test(value) ? `"${value.replace(/"/g, '""')}"` : value;
}

/** Silent MSI install with the same server URL and key as the other ways; the key is Hidden in the /l*v log. */
function msiCommand(file: string, apiUrl: string, secret: string, token = false): string {
  return `msiexec /i ${msiQuote(file)} SERVER_URL=${msiQuote(apiUrl)} ${token ? "ENROLL_TOKEN" : "API_KEY"}=${msiQuote(secret)} /qn /l*v ${MSI_LOG}`;
}

/**
 * The newest MSI on this server and its SHA-256 (from its .msi.sha256.txt), or null when the server
 * has none. Asked only when the MSI tab is opened; the checksum file is a few bytes.
 */
async function loadMsiRelease(): Promise<MsiRelease | null> {
  const release = await apiClient.get<{ tag_name?: string; assets?: ReleaseAsset[] }>(
    "/agent/releases/latest?package=msi", { showErrorToast: false });
  const msi = release?.assets?.find((a) => a.name.endsWith(".msi"));
  if (!release || !msi) return null;
  let sha256: string | null = null;
  const shaFile = release.assets?.find((a) => a.name === `${msi.name}.sha256.txt`);
  if (shaFile) {
    try {
      const response = await fetch(`${API_BASE}/agent/releases/download/${encodeURIComponent(shaFile.name)}`);
      const first = response.ok ? (await response.text()).trim().split(/\s+/)[0] : "";
      sha256 = SHA256_HEX.test(first) ? first.toLowerCase() : null;
    } catch { /* shown without a checksum */ }
  }
  return { name: msi.name, version: (release.tag_name || "").replace(/^v/, ""), sha256 };
}

/** Quotes a value for a POSIX shell command line. */
function shellQuote(value: string): string {
  return `'${value.replace(/'/g, `'\\''`)}'`;
}

/**
 * install.sh from this server, which then takes agent.sh and the unit from the server as well.
 * Downloaded first and then run: with `curl ... | sudo bash` a failed download still ends with success.
 * No variables and no `$(...)`, so it runs in bash, zsh, sh and fish alike (fish rejected
 * `f=$(mktemp)`, e.g. on CachyOS, whose default shell it is): `~`, single quotes and `&&` mean
 * the same in all of them. The home folder instead of /tmp: no other user can swap the file.
 */
const LINUX_INSTALLER_FILE = "~/octofleet-install.sh";
function linuxCommand(apiUrl: string, secret: string, token = false): string {
  const installer = `${apiUrl}/api/v1/agent/releases/linux/install.sh`;
  return `curl -fsSL ${shellQuote(installer)} -o ${LINUX_INSTALLER_FILE} && sudo bash ${LINUX_INSTALLER_FILE} --api-url ${shellQuote(apiUrl)} ${token ? "--enroll-token" : "--api-key"} ${shellQuote(secret)} && rm -f ${LINUX_INSTALLER_FILE}`;
}

function Step({ n, title, children }: { n: number; title: string; children?: ReactNode }) {
  return (
    <div className="flex items-start gap-3">
      <div className="flex items-center justify-center h-7 w-7 rounded-full bg-purple-500/20 text-purple-400 text-sm font-bold shrink-0">{n}</div>
      <div className="flex-1 min-w-0 pt-1">
        <p className="text-sm font-medium">{title}</p>
        {children && <div className="mt-2">{children}</div>}
      </div>
    </div>
  );
}

/** A command or path with a copy button next to it (not on top of it). */
function CodeLine({ display, value, copied, onCopy, color = "text-green-400" }: {
  display: string; value: string; copied: boolean; onCopy: (value: string) => void; color?: string;
}) {
  const { t } = useI18n();
  return (
    <div className="flex items-start gap-2">
      <pre className={`flex-1 min-w-0 bg-zinc-900 border border-zinc-700 rounded-lg px-3 py-2 text-xs font-mono ${color} whitespace-pre-wrap break-all`}>
        {display}
      </pre>
      <Button
        size="icon"
        variant="outline"
        className="h-8 w-8 shrink-0"
        title={copied ? t("onboarding.copied") : t("onboarding.copy")}
        aria-label={copied ? t("onboarding.copied") : t("onboarding.copy")}
        onClick={() => onCopy(value)}
      >
        {copied ? <Check className="h-3.5 w-3.5 text-green-400" /> : <Copy className="h-3.5 w-3.5" />}
      </Button>
    </div>
  );
}

/** Compact segmented control used for the OS and the install method. */
function Segmented<T extends string>({ value, options, onChange }: {
  value: T; options: { value: T; label: string; icon?: ReactNode; title?: string }[]; onChange: (value: T) => void;
}) {
  return (
    <div className="inline-flex rounded-lg border border-border bg-card p-0.5" role="tablist">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="tab"
          aria-selected={value === o.value}
          title={o.title}
          onClick={() => onChange(o.value)}
          className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${
            value === o.value ? "bg-purple-500/15 text-purple-300" : "text-muted-foreground hover:text-foreground"
          }`}
        >
          {o.icon}
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function OnboardingDialog({ trigger, open, onOpenChange }: OnboardingDialogProps) {
  const { t } = useI18n();
  const [data, setData] = useState<OnboardingData | null>(null);
  const [copied, setCopied] = useState<string | null>(null);
  const [internalOpen, setInternalOpen] = useState(false);
  const [os, setOs] = useState<"windows" | "linux">("windows");
  const [activeTab, setActiveTab] = useState<"auto" | "manual" | "msi">("auto");
  // undefined: not asked yet (or loading), null: this server has no MSI
  const [msi, setMsi] = useState<MsiRelease | null | undefined>(undefined);
  const [showKey, setShowKey] = useState(false);
  const [issued, setIssued] = useState<IssuedToken | null>(null);
  const dialogOpen = open ?? internalOpen;
  const changeOpen = onOpenChange ?? setInternalOpen;
  // Closing forgets the MSI, so the next opening shows one published meanwhile.
  const setDialogOpen = (value: boolean) => {
    if (!value) setMsi(undefined);
    changeOpen(value);
  };

  useEffect(() => {
    if (!dialogOpen) return;
    apiClient.get<OnboardingData>("/onboarding/install-command", { showErrorToast: false })
      .then(d => { if (d) setData(d); })
      .catch(() => {});
  }, [dialogOpen]);

  // The MSI is looked up when its tab is shown, once per opening of the dialog.
  const showMsi = dialogOpen && os === "windows" && activeTab === "msi";
  useEffect(() => {
    if (!showMsi || msi !== undefined) return;
    let current = true;
    loadMsiRelease().then((r) => { if (current) setMsi(r); }).catch(() => { if (current) setMsi(null); });
    return () => { current = false; };
  }, [showMsi, msi]);

  const copyToClipboard = async (text: string, label: string) => {
    if (!(await copyText(text))) {
      toast.error(t("onboarding.copyFailed"));
      return;
    }
    setCopied(label);
    setTimeout(() => setCopied(null), 2000);
  };

  const createOneTimeToken = async () => {
    const result = await apiClient.post<IssuedToken>("/enrollment-tokens", {
      name: t("onboarding.oneTimeTokenName", { date: formatDateTime(new Date()) }),
      maxUses: 1,
      expiresAt: new Date(Date.now() + 60 * 60 * 1000).toISOString(),
    });
    if (result) setIssued(result);
  };

  // The API key is shown masked unless the user asks for it; copying always uses the real value.
  const mask = (text: string) => showKey ? text : [data?.apiKey, issued?.token]
    .filter((secret): secret is string => !!secret).reduce((value, secret) => value.split(secret).join(KEY_MASK), text);

  const config = issued ? {
    DiscoveryUrl: data?.apiUrl || "",
    EnrollmentToken: issued.token,
    AutoStart: true,
    DisplayName: "",
  } : {
    InventoryApiUrl: data?.apiUrl || "",
    InventoryApiKey: data?.apiKey || "",
    AutoPushInventory: true,
    AutoStart: true,
    ScheduledPushEnabled: true,
    ScheduledPushIntervalMinutes: 30,
    DisplayName: ""
  };

  const downloadConfig = () => {
    const blob = new Blob([JSON.stringify(config, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "service-config.json";
    a.click();
    URL.revokeObjectURL(url);
  };

  const windowsCommand = issued?.installCommand || data?.command || "";
  const linuxInstall = data ? linuxCommand(data.apiUrl, issued?.token || data.apiKey, !!issued) : "";
  const msiInstall = data ? msiCommand(msi?.name || MSI_PLACEHOLDER, data.apiUrl, issued?.token || data.apiKey, !!issued) : "";
  // MSIs up to v0.9.2 split the values at ";" and fail; newer ones keep it, but older packages are still around
  const msiSemicolon = !!data && (data.apiUrl.includes(";") || (issued?.token || data.apiKey).includes(";"));
  const loading = t("onboarding.loading");

  const keyToggle = data?.apiKey ? (
    <button
      type="button"
      onClick={() => setShowKey((v) => !v)}
      className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
    >
      {showKey ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
      {showKey ? t("onboarding.hideKey") : t("onboarding.showKey")}
    </button>
  ) : null;

  return (
    <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
      {trigger && (
        <DialogTrigger asChild>
          {trigger}
        </DialogTrigger>
      )}
      {/* min-w-0 keeps long lines (commands, the config preview) from widening the dialog */}
      <DialogContent className="max-w-2xl [&>*]:min-w-0">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-xl">
            <Monitor className="h-5 w-5 text-purple-400" />
            {t("onboarding.title")}
          </DialogTitle>
          <DialogDescription>{t("onboarding.description")}</DialogDescription>
        </DialogHeader>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <BusyButton size="sm" variant="outline" onAction={() => createOneTimeToken()}>{t("enrollment.createOneTime")}</BusyButton>
          <Link href="/settings/enrollment" className="text-purple-400 hover:underline" onClick={() => setDialogOpen(false)}>{t("enrollment.manage")}</Link>
          {issued && <span className="text-amber-500">{t("enrollment.oneTime")}</span>}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2">
          <Segmented
            value={os}
            onChange={setOs}
            options={[
              { value: "windows", label: "Windows" }, // i18n-ignore
              { value: "linux", label: "Linux" }, // i18n-ignore
            ]}
          />
          {os === "windows" && (
            <Segmented
              value={activeTab}
              onChange={setActiveTab}
              options={[
                { value: "auto", label: t("onboarding.automatic"), icon: <Terminal className="h-3.5 w-3.5" /> },
                { value: "manual", label: t("onboarding.manual"), icon: <FileJson className="h-3.5 w-3.5" /> },
                { value: "msi", label: t("onboarding.msi.tab"), title: t("onboarding.msi.tabTitle"), icon: <Package className="h-3.5 w-3.5" /> },
              ]}
            />
          )}
        </div>

        {os === "windows" && activeTab === "auto" && (
          <div className="space-y-4">
            <Step n={1} title={t("onboarding.windows.step1")} />
            <Step n={2} title={t("onboarding.runCommand")}>
              <CodeLine
                display={windowsCommand ? mask(windowsCommand) : loading}
                value={windowsCommand}
                copied={copied === "windows"}
                onCopy={(v) => v && copyToClipboard(v, "windows")}
              />
              <div className="mt-1.5">{keyToggle}</div>
            </Step>
            <Step n={3} title={t("onboarding.done")}>
              <p className="text-xs text-muted-foreground">{t("onboarding.appearsSoon")}</p>
            </Step>
            <p className="bg-muted/50 border border-border rounded-lg p-3 text-xs text-muted-foreground">
              <strong className="text-foreground">{t("onboarding.whatThisDoes")}</strong> {t("onboarding.windows.whatText")}
            </p>
          </div>
        )}

        {os === "windows" && activeTab === "manual" && (
          <div className="space-y-4">
            <Step n={1} title={t("onboarding.manualSteps.step1")}>
              <BusyButton variant="outline" size="sm" onAction={downloadConfig}>
                <Download className="h-4 w-4 mr-2" /> {t("onboarding.manualSteps.download")}
              </BusyButton>
            </Step>
            <Step n={2} title={t("onboarding.manualSteps.step2")}>
              <CodeLine
                display={WINDOWS_CONFIG_PATH}
                value={WINDOWS_CONFIG_PATH}
                color="text-cyan-400"
                copied={copied === "path"}
                onCopy={(v) => copyToClipboard(v, "path")}
              />
            </Step>
            <Step n={3} title={t("onboarding.manualSteps.step3")}>
              <p className="text-xs text-muted-foreground">
                {t("onboarding.manualSteps.step3Before")}{" "}
                <a href="https://github.com/BenediktSchackenberg/octofleet/releases/latest" target="_blank" rel="noopener noreferrer" className="text-purple-400 hover:underline">GitHub Releases{/* i18n-ignore */}</a>{" "}
                {t("onboarding.manualSteps.step3After")}
              </p>
            </Step>
            <Step n={4} title={t("onboarding.manualSteps.step4")}>
              <CodeLine
                display={WINDOWS_RESTART_COMMAND}
                value={WINDOWS_RESTART_COMMAND}
                copied={copied === "restart"}
                onCopy={(v) => copyToClipboard(v, "restart")}
              />
            </Step>
            <div className="bg-muted/50 border border-border rounded-lg p-3">
              <div className="flex items-center justify-between gap-2 mb-2">
                <p className="text-xs text-muted-foreground font-medium">{t("onboarding.manualSteps.preview")}</p>
                {keyToggle}
              </div>
              <pre className="text-xs font-mono text-foreground whitespace-pre-wrap break-all">
                {mask(JSON.stringify(config, null, 2))}
              </pre>
            </div>
          </div>
        )}

        {os === "windows" && activeTab === "msi" && (
          <div className="space-y-4">
            <Step n={1} title={t("onboarding.msi.step1")}>
              {msi === undefined ? (
                <p className="text-xs text-muted-foreground">{loading}</p>
              ) : msi ? (
                <div className="space-y-1.5">
                  <Button variant="outline" size="sm" asChild>
                    <a href={`${API_BASE}/agent/releases/download/${encodeURIComponent(msi.name)}`} download={msi.name}>
                      <Download className="h-4 w-4 mr-2" /> {msi.name}
                    </a>
                  </Button>
                  <p className="text-xs text-muted-foreground">
                    {t("onboarding.msi.version", { version: msi.version })}
                    {msi.sha256 && <> · SHA-256{/* i18n-ignore */} <span className="font-mono break-all text-foreground">{msi.sha256}</span></>}
                  </p>
                </div>
              ) : (
                <p className="text-xs text-amber-600 dark:text-amber-400" data-testid="msi-none">
                  {t("onboarding.msi.none")}{" "}
                  <span className="text-muted-foreground">
                    {t("onboarding.msi.noneBefore")}{" "}
                    <a href={GITHUB_RELEASES} target="_blank" rel="noopener noreferrer" className="text-purple-600 dark:text-purple-400 hover:underline">GitHub Releases{/* i18n-ignore */}</a>{" "}
                    {t("onboarding.msi.noneAfter")}
                  </span>
                </p>
              )}
            </Step>
            <Step n={2} title={t("onboarding.msi.step2")}>
              {msiSemicolon && (
                <p className="mb-2 flex items-start gap-1.5 text-xs text-amber-600 dark:text-amber-400">
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-px" /> {t("onboarding.msi.semicolon")}
                </p>
              )}
              <CodeLine
                display={msiInstall ? mask(msiInstall) : loading}
                value={msiInstall}
                copied={copied === "msi"}
                onCopy={(v) => v && copyToClipboard(v, "msi")}
              />
              <div className="mt-1.5">{keyToggle}</div>
              <p className="mt-1.5 text-xs text-muted-foreground">{t("onboarding.msi.logNote")}</p>
            </Step>
            <Step n={3} title={t("onboarding.done")}>
              <p className="text-xs text-muted-foreground">{t("onboarding.appearsSoon")}</p>
            </Step>
            <div className="bg-muted/50 border border-border rounded-lg p-3 text-xs text-muted-foreground space-y-1.5">
              <p className="font-medium text-foreground">{t("onboarding.msi.managed")}</p>
              <p><strong className="text-foreground">Intune{/* i18n-ignore */}:</strong> {t("onboarding.msi.intune")}</p>
              <p><strong className="text-foreground">ConfigMgr{/* i18n-ignore */}:</strong> {t("onboarding.msi.configmgr")}</p>
              <p><strong className="text-foreground">{t("onboarding.msi.gpoName")}:</strong> {t("onboarding.msi.gpo")}</p>
              <p>
                <a href={MSI_README} target="_blank" rel="noopener noreferrer" className="text-purple-600 dark:text-purple-400 hover:underline">
                  {t("onboarding.msi.readme")}
                </a>
              </p>
            </div>
          </div>
        )}

        {os === "linux" && (
          <div className="space-y-4">
            <Step n={1} title={t("onboarding.linux.step1")}>
              <p className="text-xs text-muted-foreground">{t("onboarding.linux.requirements")}</p>
            </Step>
            <Step n={2} title={t("onboarding.runCommand")}>
              <CodeLine
                display={linuxInstall ? mask(linuxInstall) : loading}
                value={linuxInstall}
                copied={copied === "linux"}
                onCopy={(v) => v && copyToClipboard(v, "linux")}
              />
              <div className="mt-1.5">{keyToggle}</div>
            </Step>
            <Step n={3} title={t("onboarding.done")}>
              <p className="text-xs text-muted-foreground">{t("onboarding.appearsSoon")}</p>
            </Step>
            <p className="bg-muted/50 border border-border rounded-lg p-3 text-xs text-muted-foreground">
              <strong className="text-foreground">{t("onboarding.whatThisDoes")}</strong> {t("onboarding.linux.whatText")}
            </p>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
