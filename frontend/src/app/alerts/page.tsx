"use client";
import { BackToSettings } from "@/components/ui/BackToSettings";
import { apiClient } from "@/lib/api-client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Section, StateText } from "@/components/ui/facts";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Bell, History, ListChecks, Plus, Send, TestTube, Trash2 } from "lucide-react";
import { StandardPage } from "@/components/ui/StandardPage";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { toast } from "sonner";
import { useAuth } from "@/lib/auth-context";
import { formatDateTime } from "@/lib/format";
import Link from "next/link";
import { ALERT_EVENTS, alertEventName } from "@/lib/alert-events";
import { BusyButton } from "@/components/ui/busy-button";

interface AlertChannel {
  id: string;
  name: string;
  channel_type: string;
  config: { webhook_url?: string };
  enabled: boolean;
  created_at: string;
}

interface AlertRule {
  id: string;
  name: string;
  event_type: string;
  channel_id: string;
  channel_name: string;
  cooldown_minutes: number;
  enabled: boolean;
  /** optional filter, e.g. {"min_nodes": 5} (a JSON string from older servers) */
  condition?: Record<string, unknown> | string | null;
}

/** Events with a threshold: the rule's condition ({"min_points": 5}: a drop of at least 5 points). */
const EVENT_THRESHOLDS: Record<string, string> = {
  vulnerability_coverage_drop: 'min_points',
  vulnerability_unknown_program: 'min_nodes',
  vulnerability_kev: 'min_nodes',
};

/** "at least 5 nodes" for a rule's threshold, if it has one */
function ruleThreshold(rule: AlertRule): [string, unknown] | null {
  let condition = rule.condition;
  if (typeof condition === 'string') { try { condition = JSON.parse(condition); } catch { condition = null; } }
  const key = EVENT_THRESHOLDS[rule.event_type];
  const value = key && condition && typeof condition === 'object' ? (condition as Record<string, unknown>)[key] : undefined;
  return key && value != null ? [key, value] : null;
}

interface AlertHistoryEntry {
  id: string;
  rule_name: string | null;
  channel_name: string | null;
  event_type: string;
  event_data: { message?: string; hostname?: string; bell?: boolean } | null;
  status: string;
  error_message?: string | null;
  created_at: string;
  /** the node the alert is about, resolved by the server: its UUID and its name now */
  node_uuid?: string | null;
  node_name?: string | null;
}

const STATUS_TONE: Record<string, "good" | "bad" | undefined> = { sent: "good", failed: "bad" };
const HISTORY_STATUSES = ['sent', 'failed', 'throttled'];
const None = () => <span className="text-muted-foreground">-</span>;

export default function AlertsPage() {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const { hasPermission } = useAuth();
  const canWrite = hasPermission("alerts:write");
  const [channels, setChannels] = useState<AlertChannel[]>([]);
  const [rules, setRules] = useState<AlertRule[]>([]);
  const [history, setHistory] = useState<AlertHistoryEntry[]>([]);
  const [loading, setLoading] = useState(true);

  // New channel form
  const [showNewChannel, setShowNewChannel] = useState(false);
  const [newChannelName, setNewChannelName] = useState('');
  const [newWebhookUrl, setNewWebhookUrl] = useState('');

  // New rule form
  const [showNewRule, setShowNewRule] = useState(false);
  const [newRuleName, setNewRuleName] = useState('');
  const [newRuleEvent, setNewRuleEvent] = useState('job_failed');
  const [newRuleChannel, setNewRuleChannel] = useState('');
  const [newRuleThreshold, setNewRuleThreshold] = useState('');

  useEffect(() => {
    fetchData();
  }, []);

  async function fetchData() {
    try {
      const [channelsRes, rulesRes, historyRes] = await Promise.all([
        apiClient.get<AlertChannel[]>(`/alert-channels`, { showErrorToast: false }),
        apiClient.get<AlertRule[]>(`/alert-rules`, { showErrorToast: false }),
        apiClient.get<AlertHistoryEntry[]>(`/alert-history?limit=20`, { showErrorToast: false }),
      ]);

      if (channelsRes) setChannels(channelsRes);
      if (rulesRes) setRules(rulesRes);
      if (historyRes) setHistory(historyRes);
    } catch (e) {
      console.error('Failed to fetch alerts:', e);
    }
    setLoading(false);
  }

  async function createChannel() {
    const res = await apiClient.post(`/alert-channels`, {
        name: newChannelName,
        channel_type: 'discord',
        config: { webhook_url: newWebhookUrl },
        enabled: true
      });
    if (res) {
      setShowNewChannel(false);
      setNewChannelName('');
      setNewWebhookUrl('');
      fetchData();
    }
  }

  async function createRule() {
    const res = await apiClient.post(`/alert-rules`, {
        name: newRuleName,
        event_type: newRuleEvent,
        channel_id: newRuleChannel,
        condition: EVENT_THRESHOLDS[newRuleEvent] && newRuleThreshold
          ? { [EVENT_THRESHOLDS[newRuleEvent]]: Number(newRuleThreshold) } : {},
        cooldown_minutes: 15,
        enabled: true
      });
    if (res) {
      setShowNewRule(false);
      setNewRuleName('');
      fetchData();
    }
  }

  async function deleteChannel(id: string, name: string) {
    if (!(await confirm({ title: t("alertsPage.deleteChannelConfirm", { name }), confirmLabel: t("common.delete"),
      tone: "danger", testId: "channel-delete-confirm" }))) return;
    await apiClient.delete(`/alert-channels/${id}`);
    fetchData();
  }

  async function deleteRule(id: string, name: string) {
    if (!(await confirm({ title: t("alertsPage.deleteRuleConfirm", { name }), confirmLabel: t("common.delete"),
      tone: "danger", testId: "rule-delete-confirm" }))) return;
    await apiClient.delete(`/alert-rules/${id}`);
    fetchData();
  }

  async function testChannel(id: string) {
    const res = await apiClient.richPost<{ status: string }>(`/alert-channels/${id}/test`, {}, { showErrorToast: false });
    if (res.data?.status === 'sent') toast.success(t("alertsPage.testSent"));
    else toast.error(t("alertsPage.testFailed"), { description: res.error ?? undefined });
  }

  const enabledState = (enabled: boolean) => enabled
    ? <StateText tone="good">{t("common.active")}</StateText>
    : <span className="text-muted-foreground">{t("alertsPage.disabled")}</span>;
  const historyState = (h: AlertHistoryEntry) => {
    // only shown in the bell: no rule sent it anywhere
    if (h.event_data?.bell) return <span className="text-muted-foreground">{t("alertsPage.status.bell")}</span>;
    const text = HISTORY_STATUSES.includes(h.status) ? t(`alertsPage.status.${h.status}`) : h.status;
    return STATUS_TONE[h.status] ? <StateText tone={STATUS_TONE[h.status]}>{text}</StateText> : <span className="text-muted-foreground">{text}</span>;
  };

  return (
    <StandardPage title={t("alertsPage.title")} description={t("alertsPage.description")} back={<BackToSettings />}
      icon={<Bell className="h-6 w-6" />} loading={loading}>
      {dialog}
      <div className="space-y-14">
        <Section title={t("alertsPage.channels")} icon={Send} testId="alert-channels"
          action={canWrite && !showNewChannel && (
            <Button size="sm" variant="outline" onClick={() => setShowNewChannel(true)}>
              <Plus aria-hidden="true" />{t("alertsPage.addDiscord")}
            </Button>
          )}>
          {showNewChannel && (
            <div className="mb-6 space-y-4">
              <FormField label={t("alertsPage.columns.name")} htmlFor="alert-channel-name" className="max-w-xs">
                <Input id="alert-channel-name" placeholder={t("alertsPage.channelNamePlaceholder")}
                  value={newChannelName} onChange={e => setNewChannelName(e.target.value)} />
              </FormField>
              <FormField label={t("alertsPage.webhookPlaceholder")} htmlFor="alert-channel-webhook" className="max-w-2xl">
                <Input id="alert-channel-webhook"
                  value={newWebhookUrl} onChange={e => setNewWebhookUrl(e.target.value)} />
              </FormField>
              <div className="flex gap-2">
                <BusyButton size="sm" onAction={createChannel} disabled={!newChannelName || !newWebhookUrl}>{t("common.create")}</BusyButton>
                <Button size="sm" variant="outline" onClick={() => setShowNewChannel(false)}>{t("common.cancel")}</Button>
              </div>
            </div>
          )}
          {channels.length === 0 ? (
            <p className="border-t py-3 text-sm text-muted-foreground">{t("alertsPage.noChannels")}</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("alertsPage.columns.name")}</TableHead>
                  <TableHead>{t("alertsPage.columns.type")}</TableHead>
                  <TableHead>{t("common.status")}</TableHead>
                  {canWrite && <TableHead><span className="sr-only">{t("alertsPage.columns.actions")}</span></TableHead>}
                </TableRow>
              </TableHeader>
              <TableBody>
                {channels.map(ch => (
                  <TableRow key={ch.id}>
                    <TableCell className="font-medium">{ch.name}</TableCell>
                    <TableCell className="capitalize">{ch.channel_type}</TableCell>
                    <TableCell>{enabledState(ch.enabled)}</TableCell>
                    {canWrite && (
                      <TableCell className="text-right">
                        <BusyButton size="sm" variant="outline" onAction={() => testChannel(ch.id)}>
                          <TestTube aria-hidden="true" />{t("alertsPage.test")}
                        </BusyButton>
                        <BusyButton size="sm" variant="ghost" className="ml-2 text-red-500 hover:text-red-500"
                          aria-label={`${t("common.delete")}: ${ch.name}`} onAction={() => deleteChannel(ch.id, ch.name)}>
                          <Trash2 aria-hidden="true" />
                        </BusyButton>
                      </TableCell>
                    )}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </Section>

        <Section title={t("alertsPage.rules")} icon={ListChecks} testId="alert-rules"
          action={canWrite && !showNewRule && channels.length > 0 && (
            <Button size="sm" variant="outline" onClick={() => setShowNewRule(true)}>
              <Plus aria-hidden="true" />{t("alertsPage.addRule")}
            </Button>
          )}>
          {showNewRule && (
            <div className="mb-6 space-y-4">
              <FormField label={t("alertsPage.columns.name")} htmlFor="alert-rule-name" className="max-w-xs">
                <Input id="alert-rule-name" placeholder={t("alertsPage.ruleNamePlaceholder")}
                  value={newRuleName} onChange={e => setNewRuleName(e.target.value)} />
              </FormField>
              <FormField label={t("alertsPage.columns.event")} htmlFor="alert-rule-event" className="max-w-2xl">
                <select id="alert-rule-event" className={`${SELECT_FIELD} w-full`} value={newRuleEvent}
                  onChange={e => setNewRuleEvent(e.target.value)}>
                  {ALERT_EVENTS.map(event => <option key={event} value={event}>{alertEventName(t, event)}</option>)}
                </select>
              </FormField>
              {EVENT_THRESHOLDS[newRuleEvent] && (
                <FormField label={t(`alertsPage.thresholds.${EVENT_THRESHOLDS[newRuleEvent]}`)} htmlFor="alert-rule-threshold">
                  <Input id="alert-rule-threshold" type="number" min={1} className="w-24" data-testid="rule-threshold"
                    value={newRuleThreshold} onChange={e => setNewRuleThreshold(e.target.value)} />
                </FormField>
              )}
              <FormField label={t("alertsPage.columns.channel")} htmlFor="alert-rule-channel" className="max-w-xs">
                <select id="alert-rule-channel" className={`${SELECT_FIELD} w-full`} value={newRuleChannel}
                  onChange={e => setNewRuleChannel(e.target.value)}>
                  <option value="">{t("alertsPage.selectChannel")}</option>
                  {channels.map(ch => <option key={ch.id} value={ch.id}>{ch.name}</option>)}
                </select>
              </FormField>
              <div className="flex gap-2">
                <BusyButton size="sm" onAction={createRule} disabled={!newRuleName || !newRuleChannel}>{t("common.create")}</BusyButton>
                <Button size="sm" variant="outline" onClick={() => setShowNewRule(false)}>{t("common.cancel")}</Button>
              </div>
            </div>
          )}
          {rules.length === 0 ? (
            <p className="border-t py-3 text-sm text-muted-foreground">
              {t(channels.length === 0 ? "alertsPage.noRulesNoChannel" : "alertsPage.noRules")}
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("alertsPage.columns.name")}</TableHead>
                  <TableHead>{t("alertsPage.columns.event")}</TableHead>
                  <TableHead>{t("alertsPage.columns.channel")}</TableHead>
                  <TableHead>{t("common.status")}</TableHead>
                  {canWrite && <TableHead><span className="sr-only">{t("alertsPage.columns.actions")}</span></TableHead>}
                </TableRow>
              </TableHeader>
              <TableBody>
                {rules.map(rule => {
                  const threshold = ruleThreshold(rule);
                  return (
                    <TableRow key={rule.id}>
                      <TableCell className="font-medium">{rule.name}</TableCell>
                      <TableCell className="whitespace-normal break-words">
                        {alertEventName(t, rule.event_type)}
                        {threshold && <span className="text-muted-foreground"> ({t(`alertsPage.thresholds.${threshold[0]}Value`, { value: String(threshold[1]) })})</span>}
                      </TableCell>
                      <TableCell>{rule.channel_name || <None />}</TableCell>
                      <TableCell>{enabledState(rule.enabled)}</TableCell>
                      {canWrite && (
                        <TableCell className="text-right">
                          <BusyButton size="sm" variant="ghost" className="text-red-500 hover:text-red-500"
                            aria-label={`${t("common.delete")}: ${rule.name}`} onAction={() => deleteRule(rule.id, rule.name)}>
                            <Trash2 aria-hidden="true" />
                          </BusyButton>
                        </TableCell>
                      )}
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </Section>

        <Section title={t("alertsPage.history")} icon={History} testId="alert-history"
          action={<Link href="/notifications?kind=alert" className="text-sm text-muted-foreground hover:text-foreground hover:underline">{t("alertsPage.allNotifications")}</Link>}>
          <p className="mb-3 text-sm text-muted-foreground">{t("alertsPage.historyText")}</p>
          {history.length === 0 ? (
            <p className="border-t py-3 text-sm text-muted-foreground">{t("alertsPage.noHistory")}</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("alertsPage.columns.time")}</TableHead>
                  <TableHead>{t("alertsPage.columns.node")}</TableHead>
                  <TableHead>{t("alertsPage.columns.event")}</TableHead>
                  <TableHead>{t("alertsPage.columns.rule")}</TableHead>
                  <TableHead>{t("alertsPage.columns.channel")}</TableHead>
                  <TableHead>{t("common.status")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {history.map(h => {
                  const name = h.node_name || h.event_data?.hostname;
                  return (
                    <TableRow key={h.id} className="[&>td]:align-top">
                      <TableCell className="text-muted-foreground">{formatDateTime(h.created_at)}</TableCell>
                      <TableCell data-testid="alert-history-node">
                        {h.node_uuid ? <Link href={`/nodes/${h.node_uuid}`} className="hover:underline">{name}</Link> : name || <None />}
                      </TableCell>
                      {/* the whole message (last contact, why), wrapped: the table never scrolls sideways for it */}
                      <TableCell className="min-w-64 whitespace-normal break-words" data-testid={`alert-history-${h.event_type}`}>
                        <div>{alertEventName(t, h.event_type)}</div>
                        {h.event_data?.message && <div className="text-xs text-muted-foreground">{h.event_data.message}</div>}
                        {h.status === 'failed' && h.error_message && <div className="text-xs text-red-500">{h.error_message}</div>}
                      </TableCell>
                      <TableCell>{h.rule_name || <None />}</TableCell>
                      <TableCell>{h.channel_name || <None />}</TableCell>
                      <TableCell>{historyState(h)}</TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </Section>
      </div>
    </StandardPage>
  );
}
