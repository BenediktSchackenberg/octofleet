"use client";
/* eslint-disable react/jsx-key -- fact rows are [label, value] tuples, each value rendered once */
import { apiClient } from "@/lib/api-client";

import { useEffect, useState } from "react";
import { ThemeChoice } from "@/components/ThemeToggle";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { PageHeader } from "@/components/ui/PageHeader";
import { Key, Users, Shield, Lock, Bell, Clock, Rocket, Bug, Save, Eye, EyeOff, Check, ChevronRight, Database, KeyRound, Palette, Plug, Plus, ScrollText, Server, Settings } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Facts, Section } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { useI18n } from "@/lib/i18n-context";
import { API_BASE } from '@/lib/api-config';
import { OnboardingDialog } from "@/components/onboarding-dialog";
import { formatDateTime } from "@/lib/format";



interface EnrollmentToken {
  id: string;
  token: string;
  description: string;
  expiresAt: string;
  maxUses: number;
  useCount: number;
  createdBy: string;
  createdAt: string;
  revoked: boolean;
  status: "active" | "expired" | "exhausted" | "revoked";
}

export default function SettingsPage() {
  const searchParams = useSearchParams();
  const [tokens, setTokens] = useState<EnrollmentToken[]>([]);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [showCreateDialog, setShowCreateDialog] = useState(false);
  const [showOnboardingDialog, setShowOnboardingDialog] = useState(false);
  const [newToken, setNewToken] = useState<{token: string; installCommand: string} | null>(null);
  const [tokenError, setTokenError] = useState<string | null>(null);
  const { t } = useI18n();

  // System Settings
  const [nvdApiKey, setNvdApiKey] = useState("");
  const [nvdApiKeyMasked, setNvdApiKeyMasked] = useState(true);
  const [nvdApiKeySaved, setNvdApiKeySaved] = useState(false);
  const [savingNvdKey, setSavingNvdKey] = useState(false);

  // Create token form
  const [description, setDescription] = useState("");
  const [expiresHours, setExpiresHours] = useState(24);
  const [maxUses, setMaxUses] = useState(10);

  useEffect(() => {
    fetchTokens();
    fetchSettings();
  }, []);

  useEffect(() => {
    if (searchParams.get("tab") === "onboarding") {
      setShowOnboardingDialog(true);
    }
  }, [searchParams]);

  async function fetchSettings() {
    try {
      const data = await apiClient.get<{ value?: string }>(`/settings/nvd_api_key`, { showErrorToast: false });
      if (data) {
        if (data.value) {
          setNvdApiKey(data.value);
          setNvdApiKeySaved(true);
        }
      }
    } catch (e) {
      // Setting doesn't exist yet, that's ok
    }
  }

  async function saveNvdApiKey() {
    setSavingNvdKey(true);
    try {
      const res = await apiClient.put(`/settings/nvd_api_key`, { value: nvdApiKey }, { showErrorToast: false });
      if (res) {
        setNvdApiKeySaved(true);
        setNvdApiKeyMasked(true);
      }
    } finally {
      setSavingNvdKey(false);
    }
  }

  async function fetchTokens() {
    try {
      const data = await apiClient.get<{ tokens: EnrollmentToken[] }>(`/enrollment-tokens`, { showErrorToast: false });
      if (data) {
        setTokens(data.tokens || []);
      }
    } finally {
      setLoading(false);
    }
  }

  async function createToken() {
    setCreating(true);
    try {
      const data = await apiClient.post<{ token: string; installCommand: string }>(`/enrollment-tokens`, {
          description,
          expiresHours,
          maxUses,
          createdBy: "admin"
        }, { showErrorToast: false });
      if (data) {
        setNewToken({ token: data.token, installCommand: data.installCommand });
        fetchTokens();
        setDescription("");
        setExpiresHours(24);
        setMaxUses(10);
      } else {
        setTokenError(t("settingsPage.tokens.createError"));
      }
    } catch {
      setTokenError(t("settingsPage.tokens.createError"));
    } finally {
      setCreating(false);
    }
  }

  async function revokeToken(tokenId: string) {
    if (!confirm(t("settingsPage.tokens.confirmRevoke"))) return;
    
    await apiClient.delete(`/enrollment-tokens/${tokenId}`, { showErrorToast: false });
    fetchTokens();
  }

  const STATE_TEXT: Record<string, string> = {
    active: "text-green-600 dark:text-green-500",
    expired: "text-muted-foreground",
    exhausted: "text-amber-600 dark:text-amber-500",
    revoked: "text-red-600 dark:text-red-500",
  };
  const FIELD = "h-9 w-full rounded-md border bg-background px-3 text-sm";
  const links = [
    { href: "/settings/security", icon: Lock, title: t("settingsPage.links.security"), text: t("settingsPage.links.securityText") },
    { href: "/settings/provisioning", icon: Rocket, title: t("settingsPage.links.provisioning"), text: t("settingsPage.links.provisioningText") },
    { href: "/users", icon: Users, title: t("settingsPage.links.users"), text: t("settingsPage.links.usersText") },
    { href: "/api-keys", icon: Key, title: t("settingsPage.links.apiKeys"), text: t("settingsPage.links.apiKeysText") },
    { href: "/audit", icon: Shield, title: t("settingsPage.links.audit"), text: t("settingsPage.links.auditText") },
    { href: "/alerts", icon: Bell, title: t("settingsPage.links.alerts"), text: t("settingsPage.links.alertsText") },
    { href: "/settings/maintenance-windows", icon: Clock, title: t("settingsPage.links.maintenance"), text: t("settingsPage.links.maintenanceText") },
    { href: "/settings/vulnerability-mappings", icon: Bug, title: t("settingsPage.links.vulnMatching"), text: t("settingsPage.links.vulnMatchingText") },
    { href: "/settings/retention", icon: Database, title: t("settingsPage.links.retention"), text: t("settingsPage.links.retentionText") },
    { href: "/settings/logging", icon: ScrollText, title: t("settingsPage.links.logging"), text: t("settingsPage.links.loggingText") },
  ];

  return (
    <div className="p-6 space-y-10">
      <PageHeader
        title={t("settingsPage.title")}
        description={t("settingsPage.description")}
        actions={
          <OnboardingDialog
            open={showOnboardingDialog}
            onOpenChange={setShowOnboardingDialog}
            trigger={<Button size="sm" variant="outline"><Plus aria-hidden="true" />{t("settingsPage.addDevice")}</Button>}
          />
        }
      />

      <Section title={t("settingsPage.pagesTitle")} icon={Settings}>
        <ul className="divide-y border-y">
          {links.map(({ href, icon: Icon, title, text }) => (
            <li key={href}>
              <Link href={href} className="group flex items-center gap-3 py-2 text-sm hover:bg-muted/40">
                <Icon className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                <span className="font-medium">{title}</span>
                <span className="text-muted-foreground">{text}</span>
                <ChevronRight className="ml-auto h-4 w-4 text-muted-foreground group-hover:text-foreground" aria-hidden="true" />
              </Link>
            </li>
          ))}
        </ul>
      </Section>

      <Section title={t("settingsPage.appearance")} icon={Palette}>
        <div className="flex flex-wrap items-center gap-4 text-sm">
          <span className="w-[9.5rem] text-muted-foreground">{t("theme.heading")}</span>
          <ThemeChoice />
        </div>
      </Section>

      <Section title={t("settingsPage.integrations")} icon={Plug}>
        <div className="max-w-2xl space-y-2 text-sm">
          <label htmlFor="nvd-key" className="block font-medium">{t("settingsPage.nvd.label")}
            <span className="ml-2 font-normal text-muted-foreground">{t("settingsPage.nvd.why")}</span>
          </label>
          <div className="flex gap-2">
            <div className="relative flex-1">
              <input
                id="nvd-key"
                type={nvdApiKeyMasked && nvdApiKeySaved ? "password" : "text"}
                value={nvdApiKey}
                onChange={(e) => { setNvdApiKey(e.target.value); setNvdApiKeySaved(false); }}
                placeholder="45022E44-0009-F111-8368-129478FCB64D" /* i18n-ignore */
                className={`${FIELD} pr-10 font-mono`}
              />
              {nvdApiKeySaved && (
                <button type="button" onClick={() => setNvdApiKeyMasked(!nvdApiKeyMasked)}
                  aria-label={nvdApiKeyMasked ? t("settingsPage.nvd.show") : t("settingsPage.nvd.hide")}
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground">
                  {nvdApiKeyMasked ? <Eye className="h-4 w-4" /> : <EyeOff className="h-4 w-4" />}
                </button>
              )}
            </div>
            <Button size="sm" className="h-9" onClick={saveNvdApiKey} disabled={savingNvdKey || !nvdApiKey || nvdApiKeySaved}>
              <Save aria-hidden="true" />
              {savingNvdKey ? t("settingsPage.saving") : nvdApiKeySaved ? t("settingsPage.saved") : t("common.save")}
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">
            {t("settingsPage.nvd.get")}{" "}
            <a href="https://nvd.nist.gov/developers/request-an-api-key" target="_blank" rel="noopener noreferrer" className="text-primary hover:underline">nvd.nist.gov/developers/request-an-api-key</a>
          </p>
          {nvdApiKeySaved && (
            <p className="flex items-center gap-1.5 text-xs text-green-600 dark:text-green-500"><Check className="h-3.5 w-3.5" aria-hidden="true" />{t("settingsPage.nvd.configured")}</p>
          )}
        </div>
      </Section>

      <Section title={t("settingsPage.systemTitle")} icon={Server}>
        <div className="max-w-2xl">
          <Facts items={[[t("settingsPage.apiUrl"), <span className="font-mono">{API_BASE}</span>]]} />
        </div>
      </Section>

      <Section title={t("settingsPage.tokens.title")} icon={KeyRound}
        action={<Button size="sm" variant="outline" onClick={() => { setTokenError(null); setNewToken(null); setShowCreateDialog(true); }}><Plus aria-hidden="true" />{t("settingsPage.tokens.new")}</Button>}>
        {loading ? (
          <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
        ) : tokens.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("settingsPage.tokens.empty")}</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("settingsPage.tokens.token")}</TableHead>
                <TableHead>{t("settingsPage.tokens.state")}</TableHead>
                <TableHead>{t("settingsPage.tokens.description")}</TableHead>
                <TableHead className="text-right">{t("settingsPage.tokens.used")}</TableHead>
                <TableHead>{t("settingsPage.tokens.expires")}</TableHead>
                <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {tokens.map((token) => (
                <TableRow key={token.id}>
                  <TableCell className="font-mono">{token.token}</TableCell>
                  <TableCell><span className={STATE_TEXT[token.status] ?? ""}>{t(`settingsPage.tokens.states.${token.status}`)}</span></TableCell>
                  <TableCell className="whitespace-normal">{token.description || <span className="text-muted-foreground">-</span>}</TableCell>
                  <TableCell className="text-right tabular-nums">{token.useCount} / {token.maxUses}</TableCell>
                  <TableCell>{formatDateTime(token.expiresAt)}</TableCell>
                  <TableCell className="text-right">
                    {token.status === "active" && (
                      <Button size="sm" variant="outline" className="text-red-600 dark:text-red-500" onClick={() => revokeToken(token.id)}>{t("settingsPage.tokens.revoke")}</Button>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Section>

      <Dialog open={showCreateDialog} onOpenChange={(open) => { setShowCreateDialog(open); if (!open) setNewToken(null); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("settingsPage.tokens.createTitle")}</DialogTitle>
          </DialogHeader>
          {!newToken ? (
            <div className="space-y-4 text-sm">
              <label className="grid gap-1">{t("settingsPage.tokens.description")}
                <input type="text" value={description} onChange={(e) => setDescription(e.target.value)} className={FIELD} /></label>
              <div className="grid grid-cols-2 gap-4">
                <label className="grid gap-1">{t("settingsPage.tokens.validHours")}
                  <input type="number" min={1} value={expiresHours} onChange={(e) => setExpiresHours(parseInt(e.target.value) || 1)} className={FIELD} /></label>
                <label className="grid gap-1">{t("settingsPage.tokens.maxUses")}
                  <input type="number" min={1} value={maxUses} onChange={(e) => setMaxUses(parseInt(e.target.value) || 1)} className={FIELD} /></label>
              </div>
              {tokenError && <p role="alert" className="text-red-500">{tokenError}</p>}
            </div>
          ) : (
            <div className="space-y-3 text-sm">
              <p className="flex items-center gap-2 text-green-600 dark:text-green-500"><Check className="h-4 w-4" aria-hidden="true" />{t("settingsPage.tokens.created")}</p>
              <div>
                <div className="mb-1 text-muted-foreground">{t("settingsPage.tokens.onceVisible")}</div>
                <div className="break-all rounded-md bg-muted p-2 font-mono">{newToken.token}</div>
              </div>
              <div>
                <div className="mb-1 text-muted-foreground">{t("settingsPage.tokens.installCommand")}</div>
                <pre className="overflow-x-auto rounded-md bg-muted p-2 font-mono text-xs">{newToken.installCommand}</pre>
              </div>
            </div>
          )}
          <DialogFooter>
            <Button variant="outline" onClick={() => { setShowCreateDialog(false); setNewToken(null); }}>{t("settingsPage.tokens.close")}</Button>
            {!newToken && (
              <Button onClick={createToken} disabled={creating}>{creating ? t("settingsPage.tokens.creating") : t("settingsPage.tokens.create")}</Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
