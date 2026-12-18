'use client';

import { useCallback, useEffect, useState } from 'react';
import { RefreshCw, Radar } from 'lucide-react';
import { formatDateTime } from "@/lib/format";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { useTabParam } from "@/hooks/useTabParam";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ListPager } from "@/components/list-pager";

interface DiscoveredSystem {
  id: string;
  mac_address: string;
  ip_address: string | null;
  hostname: string | null;
  manufacturer: string | null;
  model: string | null;
  boot_mode: string | null;
  first_seen: string;
  last_seen: string;
  boot_count: number;
  status: string;
  notes: string | null;
  tags: string[] | null;
}

const STATUSES = ['discovered', 'pending', 'provisioning', 'provisioned', 'ignored'] as const;
const TABS = ['all', ...STATUSES] as const;
const PAGE = 100;

// States as coloured text: waiting for someone amber, in progress blue, done green, ignored grey
const STATUS_TEXT: Record<string, string> = {
  discovered: 'text-amber-600 dark:text-amber-500',
  pending: 'text-blue-600 dark:text-blue-400',
  provisioning: 'text-blue-600 dark:text-blue-400',
  provisioned: 'text-green-600 dark:text-green-500',
  ignored: 'text-muted-foreground',
};

export default function DiscoveredSystemsPage() {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const [tab, setTab] = useTabParam<typeof TABS[number]>('all', TABS, 'status');
  const [systems, setSystems] = useState<DiscoveredSystem[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchSystems = useCallback(async () => {
    const params = new URLSearchParams({ limit: String(PAGE), offset: String(page * PAGE) });
    if (tab !== 'all') params.append('status', tab);
    const res = await apiClient.request<{ systems?: DiscoveredSystem[]; total?: number; counts?: Record<string, number> }>(
      `/discovered-systems?${params}`, { showErrorToast: false });
    if (res.ok) {
      setSystems(res.data?.systems || []);
      setTotal(res.data?.total ?? 0);
      setCounts(res.data?.counts ?? {});
      setError(null);
    } else {
      setError(t('discoveredPage.loadError'));
    }
    setLoading(false);
  }, [tab, page, t]);

  useEffect(() => {
    fetchSystems();
    const interval = setInterval(fetchSystems, 30000);
    return () => clearInterval(interval);
  }, [fetchSystems]);

  const updateStatus = async (id: string, status: string) => {
    await apiClient.patch(`/discovered-systems/${id}`, { status });
    fetchSystems();
  };

  const deleteSystem = async (system: DiscoveredSystem) => {
    if (!(await confirm({ title: t('discoveredPage.confirmDelete', { mac: system.mac_address }), confirmLabel: t("common.remove"), tone: "danger",
      testId: "discovered-delete-confirm" }))) return;
    await apiClient.delete(`/discovered-systems/${system.id}`);
    fetchSystems();
  };

  const allCount = Object.values(counts).reduce((a, b) => a + b, 0);
  const statusLabel = (s: string) => (STATUSES as readonly string[]).includes(s) ? t(`discoveredPage.status.${s}`) : s;

  return (
    <div className="p-6 space-y-6">
      {dialog}
      <PageHeader
        title={t('discoveredPage.title')}
        description={t('discoveredPage.description')}
        actions={
          <Button size="sm" variant="outline" onClick={() => fetchSystems()}>
            <RefreshCw aria-hidden="true" />{t('common.refresh')}
          </Button>
        }
      />

      {/* the state is the filter: one tab per state with its count, kept in the URL */}
      <Tabs value={tab} onValueChange={(v) => { setTab(v); setPage(0); }}>
        <TabsList variant="line" aria-label={t('discoveredPage.statusFilter')}>
          {TABS.map((s) => (
            <TabsTrigger key={s} value={s} className={s === 'discovered' && (counts.discovered ?? 0) > 0 ? 'text-amber-600 dark:text-amber-500' : ''}>
              {s === 'all' ? t('discoveredPage.all') : statusLabel(s)}{' '}
              <span className="text-muted-foreground">{s === 'all' ? allCount : counts[s] ?? 0}</span>
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>

      {loading ? (
        <p className="text-sm text-muted-foreground">{t('common.loading')}</p>
      ) : error ? (
        <p role="alert" className="text-sm text-red-500">{error}</p>
      ) : systems.length === 0 ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <Radar className="h-4 w-4" aria-hidden="true" />
          {tab === 'all' ? t('discoveredPage.empty') : t('discoveredPage.emptyStatus', { status: statusLabel(tab) })}
        </p>
      ) : (
        <>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t('discoveredPage.mac')}</TableHead>
                <TableHead>{t('discoveredPage.ip')}</TableHead>
                <TableHead>{t('discoveredPage.hostname')}</TableHead>
                <TableHead>{t('discoveredPage.hardware')}</TableHead>
                <TableHead>{t('discoveredPage.bootMode')}</TableHead>
                <TableHead className="text-right">{t('discoveredPage.boots')}</TableHead>
                <TableHead>{t('discoveredPage.lastSeen')}</TableHead>
                <TableHead>{t('discoveredPage.statusColumn')}</TableHead>
                <TableHead><span className="sr-only">{t('common.actions')}</span></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {systems.map((system) => (
                <TableRow key={system.id}>
                  <TableCell className="font-mono">{system.mac_address}</TableCell>
                  <TableCell>{system.ip_address || '-'}</TableCell>
                  <TableCell>{system.hostname || '-'}</TableCell>
                  <TableCell className="text-muted-foreground">{[system.manufacturer, system.model].filter(Boolean).join(' ') || '-'}</TableCell>
                  <TableCell>{system.boot_mode || '-'}</TableCell>
                  <TableCell className="text-right tabular-nums">{system.boot_count}</TableCell>
                  <TableCell>{formatDateTime(system.last_seen)}</TableCell>
                  <TableCell><span className={STATUS_TEXT[system.status] ?? ''}>{statusLabel(system.status)}</span></TableCell>
                  <TableCell className="text-right">
                    <div className="flex justify-end gap-2">
                      {system.status === 'discovered' && (
                        <>
                          <Button size="sm" variant="outline" onClick={() => updateStatus(system.id, 'pending')}>{t('discoveredPage.provision')}</Button>
                          <Button size="sm" variant="outline" onClick={() => updateStatus(system.id, 'ignored')}>{t('discoveredPage.ignore')}</Button>
                        </>
                      )}
                      <Button size="sm" variant="outline" className="text-red-600 dark:text-red-500" onClick={() => deleteSystem(system)}>{t('common.delete')}</Button>
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <ListPager page={page} total={total} onPage={setPage} size={PAGE} />
        </>
      )}
    </div>
  );
}
