"use client";
import { apiClient } from "@/lib/api-client";

import { useState, useEffect } from "react";
import Link from "next/link";
import { ArrowLeft, Clock, Plus, Trash2 } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { formatTimeOfDay } from "@/lib/format";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

interface MaintenanceWindow {
  id: string;
  name: string;
  description: string | null;
  start_time: string;
  end_time: string;
  days_of_week: number[];
  timezone: string;
  is_active: boolean;
  target_type: string;
  target_id: string | null;
}

type T = (key: string, vars?: Record<string, string | number>) => string;
const FIELD = "mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm";
const DAYS = [1, 2, 3, 4, 5, 6, 7];

function CreateWindowDialog({ open, onClose, onCreated, t }: { open: boolean; onClose: () => void; onCreated: () => void; t: T }) {
  const m = (key: string) => t(`maintenancePage.${key}`);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [startTime, setStartTime] = useState("22:00");
  const [endTime, setEndTime] = useState("06:00");
  const [daysOfWeek, setDaysOfWeek] = useState([1, 2, 3, 4, 5]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const toggleDay = (day: number) => setDaysOfWeek((prev) => prev.includes(day) ? prev.filter((d) => d !== day) : [...prev, day].sort());

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError("");
    const res = await apiClient.richPost(`/maintenance-windows`, { name, description: description || null, startTime, endTime, daysOfWeek }, { showErrorToast: false });
    setLoading(false);
    if (!res.ok) { setError(res.error || m("createError")); return; }
    setName(""); setDescription("");
    onCreated();
    onClose();
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent>
        <DialogHeader><DialogTitle>{m("newWindow")}</DialogTitle></DialogHeader>
        <form onSubmit={handleSubmit} className="space-y-4 text-sm">
          <label className="block">{m("name")}
            <input type="text" value={name} onChange={(e) => setName(e.target.value)} placeholder={m("namePlaceholder")} className={FIELD} required /></label>
          <label className="block">{m("descriptionLabel")}
            <input type="text" value={description} onChange={(e) => setDescription(e.target.value)} className={FIELD} /></label>
          <div className="grid grid-cols-2 gap-4">
            <label className="block">{m("start")}<input type="time" value={startTime} onChange={(e) => setStartTime(e.target.value)} className={FIELD} required /></label>
            <label className="block">{m("end")}<input type="time" value={endTime} onChange={(e) => setEndTime(e.target.value)} className={FIELD} required /></label>
          </div>
          <fieldset>
            <legend className="mb-1">{m("days")}</legend>
            <div className="flex flex-wrap gap-3">
              {DAYS.map((day) => (
                <label key={day} className="flex items-center gap-1.5">
                  <input type="checkbox" checked={daysOfWeek.includes(day)} onChange={() => toggleDay(day)} />{m(`day.${day}`)}
                </label>
              ))}
            </div>
          </fieldset>
          {error && <p role="alert" className="text-red-500">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>{t("common.cancel")}</Button>
            <Button type="submit" disabled={loading || !name || daysOfWeek.length === 0}>{t("common.create")}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export default function MaintenanceWindowsPage() {
  const { t } = useI18n();
  const m = (key: string, vars?: Record<string, string | number>) => t(`maintenancePage.${key}`, vars);
  const [windows, setWindows] = useState<MaintenanceWindow[] | null>(null);
  const [showCreate, setShowCreate] = useState(false);

  const fetchWindows = async () => {
    const data = await apiClient.get<{ windows: MaintenanceWindow[] }>(`/maintenance-windows`, { showErrorToast: false }).catch(() => null);
    setWindows(data?.windows || []);
  };

  const toggleActive = async (w: MaintenanceWindow) => {
    await apiClient.put(`/maintenance-windows/${w.id}`, { isActive: !w.is_active }, { showErrorToast: false });
    fetchWindows();
  };

  const deleteWindow = async (w: MaintenanceWindow) => {
    if (!confirm(m("confirmDelete", { name: w.name }))) return;
    await apiClient.delete(`/maintenance-windows/${w.id}`, { showErrorToast: false });
    fetchWindows();
  };

  useEffect(() => { fetchWindows(); }, []);

  return (
    <div className="p-6 space-y-6">
      <div className="space-y-2">
        <Link href="/settings" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="h-4 w-4" aria-hidden="true" />{t("settingsPage.title")}</Link>
        <PageHeader title={m("title")} description={m("description")}
          actions={<Button size="sm" variant="outline" onClick={() => setShowCreate(true)}><Plus aria-hidden="true" />{m("newWindow")}</Button>} />
      </div>
      <p className="flex items-start gap-2 text-sm text-muted-foreground"><Clock className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />{m("hint")}</p>

      {windows === null ? (
        <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
      ) : windows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{m("empty")}</p>
      ) : (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{m("name")}</TableHead><TableHead>{m("time")}</TableHead><TableHead>{m("days")}</TableHead>
            <TableHead>{m("state")}</TableHead><TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {windows.map((w) => (
              <TableRow key={w.id} className="align-top">
                <TableCell className="whitespace-normal">
                  <div className="font-medium">{w.name}</div>
                  {w.description && <div className="text-muted-foreground">{w.description}</div>}
                </TableCell>
                <TableCell className="tabular-nums">{formatTimeOfDay(w.start_time)} - {formatTimeOfDay(w.end_time)} <span className="text-muted-foreground">{w.timezone}</span></TableCell>
                <TableCell>{w.days_of_week.map((d) => m(`day.${d}`)).join(", ")}</TableCell>
                <TableCell>{w.is_active
                  ? <span className="text-green-600 dark:text-green-500">{m("active")}</span>
                  : <span className="text-muted-foreground">{m("inactive")}</span>}</TableCell>
                <TableCell className="text-right">
                  <div className="flex justify-end gap-2">
                    <Button size="sm" variant="outline" onClick={() => toggleActive(w)}>{w.is_active ? m("deactivate") : m("activate")}</Button>
                    <Button size="sm" variant="ghost" className="text-red-600 dark:text-red-500" onClick={() => deleteWindow(w)} aria-label={m("deleteNamed", { name: w.name })}><Trash2 aria-hidden="true" /></Button>
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}

      <CreateWindowDialog open={showCreate} onClose={() => setShowCreate(false)} onCreated={fetchWindows} t={t} />
    </div>
  );
}
