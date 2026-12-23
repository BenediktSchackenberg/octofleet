"use client";
import { BackToSettings } from "@/components/ui/BackToSettings";
import { apiClient } from "@/lib/api-client";

import { useEffect, useState } from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { LoadingSpinner } from "@/components/ui-components";
import { useAuth } from "@/lib/auth-context";
import { Plus, Trash2, Key, Copy, Check, AlertTriangle } from "lucide-react";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { toast } from "sonner";
import { copyText } from "@/lib/clipboard";
import { NvdApiKeySetting } from "@/components/settings/NvdApiKeySetting";
import { BusyButton } from "@/components/ui/busy-button";



interface ApiKey {
  id: string;
  user_id: string | null;
  username: string | null;
  name: string;
  permissions: string[];
  expires_at: string | null;
  last_used: string | null;
  created_at: string;
  is_active: boolean;
}

export default function ApiKeysPage() {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const { user, isAdmin, hasPermission } = useAuth();
  const canWrite = hasPermission("api-keys:write");
  const [keys, setKeys] = useState<ApiKey[]>([]);
  const [loading, setLoading] = useState(true);
  const [showCreate, setShowCreate] = useState(false);
  const [newKeyName, setNewKeyName] = useState("");
  const [expiresDays, setExpiresDays] = useState<number | "">("");
  const [createdKey, setCreatedKey] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    fetchKeys();
  }, []);

  async function fetchKeys() {
    try {
      const res = await apiClient.get<{ keys: ApiKey[] }>(`/api-keys`, { showErrorToast: false });
      if (res) {
        setKeys(res.keys || []);
      }
    } catch (e) {
      console.error("Failed to fetch API keys:", e);
    } finally {
      setLoading(false);
    }
  }

  async function createKey() {
    try {
      const result = await apiClient.richPost<{ key: string }>(`/api-keys`, {
          name: newKeyName,
          expires_days: expiresDays ? Number(expiresDays) : null,
        }, { showErrorToast: false });
      const res = result.data;
      if (res) {
        setCreatedKey(res.key);
        setNewKeyName("");
        setExpiresDays("");
        fetchKeys();
      } else {
        toast.error(t("apiKeys.createFailed"), { description: result.error ?? undefined });
      }
    } catch (e) {
      console.error("Failed to create API key:", e);
      toast.error(t("apiKeys.createFailedConsole"));
    }
  }

  async function revokeKey(keyId: string, name: string) {
    if (!(await confirm({ title: t("apiKeys.revokeConfirm", { name }), confirmLabel: t("apiKeys.revoke"), tone: "danger",
      testId: "api-key-revoke-confirm" }))) return;
    try {
      await apiClient.delete(`/api-keys/${keyId}`, { showErrorToast: false });
      fetchKeys();
    } catch (e) {
      console.error("Failed to revoke API key:", e);
    }
  }

  async function copyToClipboard(text: string) {
    if (!(await copyText(text))) return;
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }

  function formatDate(dateStr: string | null) {
    if (!dateStr) return "-";
    return formatDateTime(dateStr, {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  if (loading) {
    return (
      <div className="min-h-screen bg-background p-6">
<BackToSettings />
<h1 className="text-2xl font-bold mb-6">{t("apiKeys.title")}</h1>
        <div className="flex justify-center py-12">
          <LoadingSpinner size="lg" />
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-background p-6">
      {dialog}
<div className="flex items-center justify-between mb-6">
        <div>
          <BackToSettings />
          <h1 className="text-2xl font-bold">{t("apiKeys.title")}</h1>
          <p className="text-muted-foreground">{t("apiKeys.subtitle")}</p>
        </div>
        {canWrite && (
          <Button onClick={() => setShowCreate(true)}>
            <Plus className="h-4 w-4 mr-2" /> {t("apiKeys.createKey")}
          </Button>
        )}
      </div>

      {/* Created Key Alert */}
      {createdKey && (
        <Card className="mb-6 border-yellow-500/50">
          <CardHeader className="pb-2">
            <CardTitle className="text-lg flex items-center gap-2 text-yellow-500">
              <AlertTriangle className="h-5 w-5" />
              {t("apiKeys.saveNowTitle")}
            </CardTitle>
            <CardDescription>
              {t("apiKeys.saveNowHint")}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="flex items-center gap-2">
              <code className="flex-1 p-3 bg-zinc-800 rounded font-mono text-sm break-all">
                {createdKey}
              </code>
              <Button
                variant="outline"
                size="sm"
                onClick={() => copyToClipboard(createdKey)}
              >
                {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
              </Button>
            </div>
            <Button
              variant="ghost"
              size="sm"
              className="mt-2"
              onClick={() => setCreatedKey(null)}
            >
              {t("apiKeys.savedConfirm")}
            </Button>
          </CardContent>
        </Card>
      )}

      {/* Create Key Form */}
      {showCreate && !createdKey && (
        <Card className="mb-6">
          <CardHeader>
            <CardTitle>{t("apiKeys.createTitle")}</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="grid gap-4 md:grid-cols-2">
              <div>
                <label className="text-sm font-medium">{t("common.name")} *</label>
                <input
                  type="text"
                  value={newKeyName}
                  onChange={(e) => setNewKeyName(e.target.value)}
                  className="w-full mt-1 px-3 py-2 bg-secondary border border-input rounded-md"
                  placeholder={t("apiKeys.namePlaceholder")}
                />
              </div>
              <div>
                <label className="text-sm font-medium">{t("apiKeys.expiresDays")}</label>
                <input
                  type="number"
                  value={expiresDays}
                  onChange={(e) => setExpiresDays(e.target.value ? parseInt(e.target.value) : "")}
                  className="w-full mt-1 px-3 py-2 bg-secondary border border-input rounded-md"
                  placeholder={t("apiKeys.expiresPlaceholder")}
                />
              </div>
            </div>
            <div className="flex gap-2 mt-4">
              <BusyButton onAction={createKey} disabled={!newKeyName}>
                {t("apiKeys.createKey")}
              </BusyButton>
              <Button variant="outline" onClick={() => setShowCreate(false)}>
                {t("common.cancel")}
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Keys Table */}
      <Card>
        <CardContent className="pt-6">
          {keys.length === 0 ? (
            <div className="text-center py-12 text-muted-foreground">
              <Key className="h-12 w-12 mx-auto mb-4 opacity-30" />
              <p>{t("apiKeys.noKeys")}</p>
              <p className="text-sm mt-2">{t("apiKeys.emptyHint")}</p>
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("common.name")}</TableHead>
                  {isAdmin() && <TableHead>{t("apiKeys.owner")}</TableHead>}
                  <TableHead>{t("apiKeys.created")}</TableHead>
                  <TableHead>{t("apiKeys.expires")}</TableHead>
                  <TableHead>{t("apiKeys.lastUsed")}</TableHead>
                  <TableHead>{t("common.status")}</TableHead>
                  <TableHead className="text-right">{t("common.actions")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {keys.map((key) => (
                  <TableRow key={key.id} className={!key.is_active ? "opacity-50" : ""}>
                    <TableCell>
                      <div className="flex items-center gap-2">
                        <Key className="h-4 w-4 text-muted-foreground" />
                        <span className="font-medium">{key.name}</span>
                      </div>
                    </TableCell>
                    {isAdmin() && (
                      <TableCell className="text-muted-foreground">
                        {key.username || t("apiKeys.system")}
                      </TableCell>
                    )}
                    <TableCell className="text-muted-foreground text-sm">
                      {formatDate(key.created_at)}
                    </TableCell>
                    <TableCell className="text-sm">
                      {key.expires_at ? (
                        new Date(key.expires_at) < new Date() ? (
                          <Badge variant="destructive">{t("apiKeys.expired")}</Badge>
                        ) : (
                          formatDate(key.expires_at)
                        )
                      ) : (
                        <span className="text-muted-foreground">{t("apiKeys.never")}</span>
                      )}
                    </TableCell>
                    <TableCell className="text-muted-foreground text-sm">
                      {formatDate(key.last_used)}
                    </TableCell>
                    <TableCell>
                      <Badge variant={key.is_active ? "default" : "destructive"}>
                        {key.is_active ? t("apiKeys.active") : t("apiKeys.revoked")}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-right">
                      {canWrite && key.is_active && (
                        <BusyButton
                          variant="ghost"
                          size="sm"
                          onAction={() => revokeKey(key.id, key.name)}
                          className="text-red-500 hover:text-red-400"
                        >
                          <Trash2 className="h-4 w-4" />
                        </BusyButton>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
      {/* Keys Octofleet itself uses to call other services (moved here from the Settings page). */}
      {hasPermission("settings:write") && (
        <Card className="mt-6">
          <CardHeader>
            <CardTitle>{t("apiKeys.usesTitle")}</CardTitle>
            <CardDescription>{t("apiKeys.usesText")}</CardDescription>
          </CardHeader>
          <CardContent>
            <NvdApiKeySetting />
          </CardContent>
        </Card>
      )}
    </div>
  );
}
