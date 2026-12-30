'use client';
import { apiClient } from "@/lib/api-client";

import { useState, useEffect } from 'react';
import { useRouter } from 'next/navigation';
import Link from 'next/link';
import { ArrowLeft, ArrowRight, Shield, CheckCircle } from 'lucide-react';
import { StateText } from "@/components/ui/facts";
import { useI18n } from "@/lib/i18n-context";
import { isKblessKey } from "@/lib/update-tables";
import { codeLabel } from "../../patch-labels";

interface PatchItem { id: string; kb_id: string; title: string; severity: string; is_approved: boolean; }
interface Ring { id: string; name: string; description: string; node_group_id: string | null; }
/** The server's answer to a dry run: how many Windows nodes the target reaches */
interface Preview { node_count: number; skipped: number; restart_pending?: number; }
// The whole fleet is a choice of its own, never the default (and needs a confirmation naming the count)
const ALL_NODES = '__all__';
// The reboot policies the server accepts
const REBOOT_POLICIES = ['no_reboot', 'schedule', 'force'] as const;

export default function NewDeploymentPage() {
  const { t } = useI18n();
  const router = useRouter();
  const [step, setStep] = useState(1);
  const [patches, setPatches] = useState<PatchItem[]>([]);
  const [rings, setRings] = useState<Ring[]>([]);
  const [selectedPatches, setSelectedPatches] = useState<string[]>([]);
  const [selectedRing, setSelectedRing] = useState('');
  const [name, setName] = useState('');
  const [rebootPolicy, setRebootPolicy] = useState('no_reboot');
  const [creating, setCreating] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [confirmAll, setConfirmAll] = useState(false);

  const getToken = () => localStorage.getItem('token');

  useEffect(() => {
    const token = getToken();
    const headers = { 'Authorization': `Bearer ${token}` };
    Promise.all([
      apiClient.get<{ items: PatchItem[] }>(`/patches/catalog?approved=true&limit=500`, { showErrorToast: false }),
      apiClient.get<Ring[]>(`/patches/rings`, { showErrorToast: false }),
    ]).then(([catData, ringData]) => {
      setPatches(catData?.items || []);
      setRings(ringData as Ring[] || []);
    });
  }, []);

  const togglePatch = (id: string) => {
    setSelectedPatches(prev => prev.includes(id) ? prev.filter(p => p !== id) : [...prev, id]);
  };

  const allNodes = selectedRing === ALL_NODES;
  const body = () => ({
    name, patches: selectedPatches, reboot_policy: rebootPolicy,
    ...(allNodes ? { all_nodes: true, expected_node_count: preview?.node_count } : { ring_id: selectedRing }),
  });

  // Step 3 shows how many nodes the deployment reaches - the server counts them (dry run), and refuses
  // there already what it would refuse on create (no group, not approved)
  const loadPreview = async () => {
    setPreview(null); setPreviewError(null); setConfirmAll(false);
    const res = await apiClient.request<Preview>(`/patches/deployments`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, showErrorToast: false,
      body: JSON.stringify({ ...body(), expected_node_count: undefined, dry_run: true }),
    });
    if (res.ok && res.data) setPreview(res.data);
    else setPreviewError(res.error || t("patchDeployment.previewFailed"));
  };

  const create = async () => {
    if (creating) return; // prevent double-click
    setCreating(true);
    try {
      const res = await apiClient.post<{ id: string }>(`/patches/deployments`, body());
      const id = (res as any)?.data?.id || (res as any)?.id;
      if (id) {
        router.push(`/patches/deployments/${id}`);
      } else {
        // refused (the toast says why, e.g. not approved or the fleet changed): stay, count again
        setCreating(false);
        void loadPreview();
      }
    } catch {
      setCreating(false);
    }
  };

  return (
    <div className="p-6 space-y-6 max-w-4xl mx-auto">
      <Link href="/patches" className="text-cyan-400 hover:text-cyan-300 flex items-center gap-1 text-sm"><ArrowLeft className="h-4 w-4" /> {t("patchDeployment.backToPatches")}</Link>
      <h1 className="text-2xl font-bold text-foreground flex items-center gap-2"><Shield className="h-7 w-7 text-cyan-400" /> {t("routes.newPatchDeployment")}</h1>

      {/* Progress */}
      <div className="flex items-center gap-2">
        {[1,2,3].map(s => (
          <div key={s} className={`flex-1 h-2 rounded-full ${step >= s ? 'bg-cyan-500' : 'bg-muted'}`} />
        ))}
      </div>
      <div className="flex justify-between text-xs text-muted-foreground">
        <span>{t("patchDeployment.stepPatches")}</span><span>{t("patchDeployment.stepTarget")}</span><span>{t("patchDeployment.stepConfirm")}</span>
      </div>

      {/* Step 1: Select Patches */}
      {step === 1 && (
        <div className="space-y-4">
          <p className="text-sm text-muted-foreground">{t("patchDeployment.selectHint")}</p>
          <div className="bg-card border border-border rounded-xl max-h-96 overflow-y-auto">
            {patches.map(p => (
              <label key={p.id} className="flex items-center gap-3 p-3 border-b border-border hover:bg-muted/50 cursor-pointer">
                <input type="checkbox" checked={selectedPatches.includes(p.id)} onChange={() => togglePatch(p.id)}
                  className="rounded border-border" />
                <div className="flex-1">
                  <span className="text-foreground text-sm">{p.title}</span>
                  {p.kb_id && !isKblessKey(p.kb_id) && <span className="ml-2 text-xs font-mono text-muted-foreground">{p.kb_id}</span>}
                </div>
                {p.severity && <span className={`text-xs px-2 py-0.5 rounded ${p.severity === 'critical' ? 'bg-red-500/10 text-red-400' : 'bg-yellow-500/10 text-yellow-400'}`}>{codeLabel(t, 'patchesPage.severity', p.severity)}</span>}
              </label>
            ))}
            {patches.length === 0 && <div className="p-8 text-center text-muted-foreground">{t("patchDeployment.noApproved")}</div>}
          </div>
          <div className="flex justify-end">
            <button disabled={selectedPatches.length === 0} onClick={() => setStep(2)}
              className="px-4 py-2 bg-cyan-600 text-white rounded-lg disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted flex items-center gap-2">
              {t("common.next")} <ArrowRight className="h-4 w-4" />
            </button>
          </div>
        </div>
      )}

      {/* Step 2: Ring & Policy */}
      {step === 2 && (
        <div className="space-y-4">
          <div>
            <label className="block text-sm font-medium text-foreground mb-1">{t("patchDeployment.name")}</label>
            <input value={name} onChange={e => setName(e.target.value)}
              placeholder={t("patchDeployment.namePlaceholder")}
              className="w-full px-3 py-2 bg-card border border-border rounded-lg text-foreground" />
          </div>
          <div>
            <label htmlFor="deployment-target" className="block text-sm font-medium text-foreground mb-1">{t("patchDeployment.target")}</label>
            <select id="deployment-target" value={selectedRing} onChange={e => setSelectedRing(e.target.value)}
              className="w-full px-3 py-2 bg-card border border-border rounded-lg text-foreground">
              <option value="" disabled>{t("patchDeployment.chooseTarget")}</option>
              {rings.map(r => (
                <option key={r.id} value={r.id} disabled={!r.node_group_id}>
                  {r.node_group_id ? `${r.name}${r.description ? ` - ${r.description}` : ''}` : t("patchDeployment.ringWithoutGroup", { name: r.name })}
                </option>
              ))}
              <option value={ALL_NODES}>{t("patchDeployment.allNodes")}</option>
            </select>
            <p className="mt-1 text-xs text-muted-foreground">{t("patchDeployment.targetHint")}</p>
          </div>
          <div>
            <label className="block text-sm font-medium text-foreground mb-1">{t("patchesPage.columns.rebootPolicy")}</label>
            <select value={rebootPolicy} onChange={e => setRebootPolicy(e.target.value)}
              className="w-full px-3 py-2 bg-card border border-border rounded-lg text-foreground">
              {REBOOT_POLICIES.map(policy => <option key={policy} value={policy}>{t(`patchesPage.rebootPolicy.${policy}`)}</option>)}
            </select>
          </div>
          <div className="flex justify-between">
            <button onClick={() => setStep(1)} className="px-4 py-2 bg-muted text-foreground rounded-lg">{t("common.back")}</button>
            <button disabled={!name || !selectedRing} onClick={() => { setStep(3); void loadPreview(); }}
              className="px-4 py-2 bg-cyan-600 text-white rounded-lg disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted flex items-center gap-2">
              {t("common.next")} <ArrowRight className="h-4 w-4" />
            </button>
          </div>
        </div>
      )}

      {/* Step 3: Confirm */}
      {step === 3 && (
        <div className="space-y-4">
          <div className="bg-card border border-border rounded-xl p-6 space-y-3">
            <h3 className="font-semibold text-foreground">{t("patchDeployment.summary")}</h3>
            <div className="text-sm"><span className="text-muted-foreground">{t("common.name")}:</span> <span className="text-foreground">{name}</span></div>
            <div className="text-sm"><span className="text-muted-foreground">{t("patchDeployment.patches")}:</span> <span className="text-foreground">{t("patchDeployment.selectedCount", { count: selectedPatches.length })}</span></div>
            <div className="text-sm"><span className="text-muted-foreground">{t("patchDeployment.target")}:</span> <span className="text-foreground">{allNodes ? t("patchDeployment.allNodes") : rings.find(r => r.id === selectedRing)?.name}</span></div>
            <div className="text-sm" data-testid="deployment-node-count">
              {preview ? <span className="text-foreground">{t("patchDeployment.nodeCount", { count: preview.node_count })}{preview.skipped ? ` ${t("patchDeployment.skipped", { count: preview.skipped })}` : ''}</span>
                : previewError ? <span className="text-red-500">{previewError}</span>
                : <span className="text-muted-foreground">{t("patchDeployment.counting")}</span>}
            </div>
            {!!preview?.restart_pending && (
              <p className="text-sm" data-testid="deployment-restart-first"><StateText tone="warn">{t("patchDeployment.restartFirst", { count: preview.restart_pending })}</StateText></p>
            )}
            {allNodes && preview && (
              <label className="flex items-center gap-2 text-sm text-amber-500">
                <input type="checkbox" checked={confirmAll} onChange={e => setConfirmAll(e.target.checked)} className="rounded border-border" />
                {t("patchDeployment.confirmAll", { count: preview.node_count })}
              </label>
            )}
            <div className="text-sm"><span className="text-muted-foreground">{t("patchesPage.columns.rebootPolicy")}:</span> <span className="text-foreground">{t(`patchesPage.rebootPolicy.${rebootPolicy}`)}</span></div>
          </div>
          <div className="flex justify-between">
            <button onClick={() => setStep(2)} className="px-4 py-2 bg-muted text-foreground rounded-lg">{t("common.back")}</button>
            <button onClick={create} aria-busy={creating || undefined} disabled={creating || !preview || (allNodes && !confirmAll)}
              className="px-4 py-2 bg-green-600 text-white rounded-lg disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted flex items-center gap-2">
              <CheckCircle className="h-4 w-4" /> {creating ? t("patchDeployment.creating") : t("patchDeployment.create")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
