'use client';
import { useTabParam } from "@/hooks/useTabParam";
import { apiClient } from "@/lib/api-client";

import { useState, useEffect } from 'react';
import Link from 'next/link';
import { PageHeader } from "@/components/ui/PageHeader";
import { Boxes, LayoutTemplate, Plus } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { useAuth } from "@/lib/auth-context";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

interface ServiceClass {
  id: string;
  name: string;
  description: string;
  service_type: string;
  min_nodes: number;
  max_nodes: number;
  service_count: number;
}

interface Service {
  id: string;
  name: string;
  description: string;
  class_name: string;
  status: string;
  active_nodes: number;
  created_at: string;
}



const STATUS_TEXT: Record<string, string> = {
  provisioning: 'text-blue-600 dark:text-blue-400',
  healthy: 'text-green-600 dark:text-green-500',
  degraded: 'text-amber-600 dark:text-amber-500',
  failed: 'text-red-600 dark:text-red-500',
  stopped: 'text-muted-foreground',
};
const STATUSES = ['provisioning', 'healthy', 'degraded', 'failed', 'stopped'];
type T = (key: string, vars?: Record<string, string | number>) => string;
const FIELD = "w-full rounded-md border bg-background px-3 py-2 text-sm";

export default function ServicesPage() {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const [services, setServices] = useState<Service[]>([]);
  const [serviceClasses, setServiceClasses] = useState<ServiceClass[]>([]);
  const [loading, setLoading] = useState(true);
  const [activeTab, setActiveTab] = useTabParam<'services' | 'classes'>('services', ['services', 'classes']);
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [showCreateClassModal, setShowCreateClassModal] = useState(false);

  useEffect(() => {
    fetchData();
  }, []);

  const fetchData = async () => {
    const [servicesData, classesData] = await Promise.all([
      apiClient.get<{ services: Service[] }>(`/services`, { showErrorToast: false }).catch(() => null),
      apiClient.get<{ serviceClasses: ServiceClass[] }>(`/service-classes`, { showErrorToast: false }).catch(() => null),
    ]);
    setServices(servicesData?.services || []);
    setServiceClasses(classesData?.serviceClasses || []);
    setLoading(false);
  };

  const statusLabel = (s: string) => STATUSES.includes(s) ? t(`servicesPage.status.${s}`) : s;

  return (
    <div className="p-6 space-y-8">
      <PageHeader
        title={t("servicesPage.title")}
        description={t("servicesPage.description")}
        actions={!(hasPermission("settings:write") && hasPermission("jobs:create")) ? undefined : activeTab === 'services'
          ? <Button size="sm" variant="outline" onClick={() => setShowCreateModal(true)}><Plus aria-hidden="true" />{t("servicesPage.newService")}</Button>
          : <Button size="sm" variant="outline" onClick={() => setShowCreateClassModal(true)}><Plus aria-hidden="true" />{t("servicesPage.newTemplate")}</Button>}
      />

      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList variant="line">
          <TabsTrigger value="services"><Boxes aria-hidden="true" />{t("servicesPage.tabs.services")} <span className="text-muted-foreground">{services.length}</span></TabsTrigger>
          <TabsTrigger value="classes"><LayoutTemplate aria-hidden="true" />{t("servicesPage.tabs.templates")} <span className="text-muted-foreground">{serviceClasses.length}</span></TabsTrigger>
        </TabsList>
      </Tabs>

      {loading ? (
        <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
      ) : activeTab === 'services' ? (
        services.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("servicesPage.noServices")}</p>
        ) : (
          <Table>
            <TableHeader><TableRow>
              <TableHead>{t("servicesPage.name")}</TableHead><TableHead>{t("servicesPage.template")}</TableHead>
              <TableHead>{t("servicesPage.state")}</TableHead><TableHead className="text-right">{t("servicesPage.nodes")}</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {services.map((service) => (
                <TableRow key={service.id} className="align-top">
                  <TableCell className="whitespace-normal">
                    <Link href={`/services/${service.id}`} className="font-medium text-primary hover:underline">{service.name}</Link>
                    {service.description && <div className="text-muted-foreground">{service.description}</div>}
                  </TableCell>
                  <TableCell>{service.class_name}</TableCell>
                  <TableCell><span className={STATUS_TEXT[service.status] ?? ''}>{statusLabel(service.status)}</span></TableCell>
                  <TableCell className="text-right tabular-nums">{service.active_nodes}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )
      ) : (
        serviceClasses.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("servicesPage.noTemplates")}</p>
        ) : (
          <Table>
            <TableHeader><TableRow>
              <TableHead>{t("servicesPage.name")}</TableHead><TableHead>{t("servicesPage.type")}</TableHead>
              <TableHead className="text-right">{t("servicesPage.nodeRange")}</TableHead><TableHead className="text-right">{t("servicesPage.usedBy")}</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {serviceClasses.map((sc) => (
                <TableRow key={sc.id} className="align-top">
                  <TableCell className="whitespace-normal">
                    <div className="font-medium">{sc.name}</div>
                    {sc.description && <div className="text-muted-foreground">{sc.description}</div>}
                  </TableCell>
                  <TableCell>{sc.service_type === 'cluster' ? t("servicesPage.cluster") : sc.service_type === 'single' ? t("servicesPage.single") : sc.service_type}</TableCell>
                  <TableCell className="text-right tabular-nums">{sc.min_nodes}-{sc.max_nodes}</TableCell>
                  <TableCell className="text-right tabular-nums">{sc.service_count}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )
      )}

      <CreateServiceModal open={showCreateModal} serviceClasses={serviceClasses} t={t}
        onClose={() => setShowCreateModal(false)} onCreated={() => { setShowCreateModal(false); fetchData(); }} />
      <CreateClassModal open={showCreateClassModal} t={t}
        onClose={() => setShowCreateClassModal(false)} onCreated={() => { setShowCreateClassModal(false); fetchData(); }} />
    </div>
  );
}

function CreateServiceModal({ open, serviceClasses, onClose, onCreated, t }: {
  open: boolean; serviceClasses: ServiceClass[]; onClose: () => void; onCreated: () => void; t: T;
}) {
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [classId, setClassId] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const chosen = classId || serviceClasses[0]?.id || '';

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    const res = await apiClient.richPost(`/services`, { name, description, classId: chosen }, { showErrorToast: false });
    setSaving(false);
    if (res.ok) { setName(''); setDescription(''); setError(null); onCreated(); }
    else setError(res.error || t("servicesPage.createError"));
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent>
        <DialogHeader><DialogTitle>{t("servicesPage.newService")}</DialogTitle></DialogHeader>
        <form onSubmit={handleSubmit} className="space-y-4 text-sm">
          <label className="grid gap-1">{t("servicesPage.template")}
            <select value={chosen} onChange={(e) => setClassId(e.target.value)} className={FIELD} required>
              {serviceClasses.map((sc) => <option key={sc.id} value={sc.id}>{sc.name}</option>)}
            </select></label>
          <label className="grid gap-1">{t("servicesPage.name")}
            <input name="name" type="text" value={name} onChange={(e) => setName(e.target.value)} className={FIELD} placeholder="my-web-service" required /></label>{/* i18n-ignore */}
          <label className="grid gap-1">{t("servicesPage.descriptionLabel")}
            <textarea value={description} onChange={(e) => setDescription(e.target.value)} className={FIELD} rows={2} /></label>
          {error && <p role="alert" className="text-red-500">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>{t("common.cancel")}</Button>
            <Button type="submit" disabled={saving || !chosen}>{saving ? t("servicesPage.creating") : t("common.create")}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function CreateClassModal({ open, onClose, onCreated, t }: { open: boolean; onClose: () => void; onCreated: () => void; t: T }) {
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [serviceType, setServiceType] = useState('single');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    const res = await apiClient.richPost(`/service-classes`, { name, description, serviceType }, { showErrorToast: false });
    setSaving(false);
    if (res.ok) { setName(''); setDescription(''); setError(null); onCreated(); }
    else setError(res.error || t("servicesPage.createError"));
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent>
        <DialogHeader><DialogTitle>{t("servicesPage.newTemplate")}</DialogTitle></DialogHeader>
        <form onSubmit={handleSubmit} className="space-y-4 text-sm">
          <label className="grid gap-1">{t("servicesPage.name")}
            <input name="name" type="text" value={name} onChange={(e) => setName(e.target.value)} className={FIELD} placeholder="nginx-webserver" required /></label>{/* i18n-ignore */}
          <label className="grid gap-1">{t("servicesPage.type")}
            <select value={serviceType} onChange={(e) => setServiceType(e.target.value)} className={FIELD}>
              <option value="single">{t("servicesPage.single")}</option>
              <option value="cluster">{t("servicesPage.cluster")}</option>
            </select></label>
          <label className="grid gap-1">{t("servicesPage.descriptionLabel")}
            <textarea value={description} onChange={(e) => setDescription(e.target.value)} className={FIELD} rows={2} /></label>
          {error && <p role="alert" className="text-red-500">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>{t("common.cancel")}</Button>
            <Button type="submit" disabled={saving}>{saving ? t("servicesPage.creating") : t("common.create")}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
