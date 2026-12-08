"use client";
/* eslint-disable react/jsx-key -- fact rows are [label, value] tuples, each value rendered once */
import { apiClient } from "@/lib/api-client";

import { Fragment, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { ArrowLeft, ChevronDown, ChevronRight, ExternalLink, Layers, Package as PackageIcon, Pencil, Plus } from "lucide-react";
import { FavoriteButton } from "@/components/FavoriteButton";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Facts, FactGroup, FactGroups, Section } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDate, formatNumber } from "@/lib/format";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { PACKAGE_CATEGORIES, categoryLabel } from "@/lib/package-categories";



interface DetectionRule {
  id: string;
  order: number;
  type: string;
  config: Record<string, unknown>;
  operator: string;
}

interface PackageVersion {
  id: string;
  version: string;
  filename: string;
  fileSize: number | null;
  sha256Hash: string | null;
  installCommand: string | null;
  requiresReboot: boolean;
  requiresAdmin: boolean;
  silentInstall: boolean;
  isLatest: boolean;
  isActive: boolean;
  releaseDate: string | null;
  releaseNotes: string | null;
  detectionRules?: DetectionRule[];
}

interface Package {
  id: string;
  name: string;
  displayName: string;
  vendor: string | null;
  description: string | null;
  category: string | null;
  osType: string;
  architecture: string;
  homepageUrl: string | null;
  iconUrl: string | null;
  tags: string[];
  isActive: boolean;
  createdAt: string;
  versions: PackageVersion[];
}

/** The detection rule types with a name (packageDetail.ruleTypes.<type>); others are shown as stored. */
const RULE_TYPES = ["msi", "registry", "file", "service", "script"];

/** A dialog of this page in the shared dialog: closing it (x, Escape, outside) is Cancel */
function FormDialog({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="max-w-lg">
        <DialogHeader><DialogTitle>{title}</DialogTitle></DialogHeader>
        {children}
      </DialogContent>
    </Dialog>
  );
}

function DialogButtons({ onClose, submitLabel, disabled }: { onClose: () => void; submitLabel: string; disabled: boolean }) {
  const { t } = useI18n();
  return (
    <DialogFooter className="gap-2 pt-2">
      <Button type="button" variant="outline" onClick={onClose}>{t("common.cancel")}</Button>
      <Button type="submit" disabled={disabled}>{submitLabel}</Button>
    </DialogFooter>
  );
}

function ErrorLine({ error }: { error: string }) {
  return error ? <p role="alert" className="text-sm text-red-600 dark:text-red-500">{error}</p> : null;
}

function EditPackageDialog({ pkg, onClose, onUpdated }: { pkg: Package; onClose: () => void; onUpdated: () => void }) {
  const { t } = useI18n();
  const [displayName, setDisplayName] = useState(pkg.displayName);
  const [vendor, setVendor] = useState(pkg.vendor || "");
  const [description, setDescription] = useState(pkg.description || "");
  const [category, setCategory] = useState(pkg.category || "");
  const [homepageUrl, setHomepageUrl] = useState(pkg.homepageUrl || "");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError("");

    try {
      const data = await apiClient.put<Record<string, any>>(`/packages/${pkg.id}`, {
          displayName,
          vendor: vendor || null,
          description: description || null,
          category: category || null,
          homepageUrl: homepageUrl || null,
        }, { showErrorToast: false });

      if (!data) {
        throw new Error((data as any)?.detail || t("packageDetail.updatePackageFailed"));
      }

      onUpdated();
      onClose();
    } catch (err: any) {
      setError(err instanceof Error ? err.message : t("packagesPage.unknownError"));
    } finally {
      setLoading(false);
    }
  };

  return (
    <FormDialog title={t("packageDetail.editPackage")} onClose={onClose}>
      <ErrorLine error={error} />
      <form onSubmit={handleSubmit} className="space-y-4">
        <FormField label={t("packagesPage.displayName")} htmlFor="edit-display-name" required>
          <Input id="edit-display-name" type="text" value={displayName} onChange={(e) => setDisplayName(e.target.value)} required />
        </FormField>

        <div className="grid grid-cols-2 gap-4">
          <FormField label={t("packagesPage.vendor")} htmlFor="edit-vendor">
            <Input id="edit-vendor" type="text" value={vendor} onChange={(e) => setVendor(e.target.value)} />
          </FormField>
          <FormField label={t("packagesPage.category")} htmlFor="edit-category">
            <select id="edit-category" value={category} onChange={(e) => setCategory(e.target.value)} className={`${SELECT_FIELD} w-full`}>
              <option value="">{t("packagesPage.selectCategory")}</option>
              {PACKAGE_CATEGORIES.map((c) => (
                <option key={c} value={c}>{t(`packagesPage.categoryNames.${c}`)}</option>
              ))}
            </select>
          </FormField>
        </div>

        <FormField label={t("packageDetail.homepageUrl")} htmlFor="edit-homepage">
          <Input id="edit-homepage" type="url" value={homepageUrl} onChange={(e) => setHomepageUrl(e.target.value)}
            placeholder="https://..." /* i18n-ignore: URL example */ />
        </FormField>

        <FormField label={t("common.description")} htmlFor="edit-description">
          <Textarea id="edit-description" value={description} onChange={(e) => setDescription(e.target.value)} rows={3} />
        </FormField>

        <DialogButtons onClose={onClose} disabled={loading || !displayName}
          submitLabel={loading ? t("packageDetail.saving") : t("common.save")} />
      </form>
    </FormDialog>
  );
}

function EditVersionDialog({ packageId, version, onClose, onUpdated }: { packageId: string; version: PackageVersion; onClose: () => void; onUpdated: () => void }) {
  const { t } = useI18n();
  const [installCommand, setInstallCommand] = useState(version.installCommand || "");
  const [uninstallCommand, setUninstallCommand] = useState("");
  const [silentInstall, setSilentInstall] = useState(version.silentInstall);
  const [requiresAdmin, setRequiresAdmin] = useState(version.requiresAdmin);
  const [requiresReboot, setRequiresReboot] = useState(version.requiresReboot);
  const [releaseNotes, setReleaseNotes] = useState(version.releaseNotes || "");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError("");

    try {
      const data = await apiClient.put<Record<string, any>>(`/packages/${packageId}/versions/${version.id}`, {
          installCommand: installCommand || null,
          uninstallCommand: uninstallCommand || null,
          silentInstall,
          requiresAdmin,
          requiresReboot,
          releaseNotes: releaseNotes || null,
        }, { showErrorToast: false });

      if (!data) {
        throw new Error((data as any)?.detail || t("packageDetail.updateVersionFailed"));
      }

      onUpdated();
      onClose();
    } catch (err: any) {
      setError(err instanceof Error ? err.message : t("packagesPage.unknownError"));
    } finally {
      setLoading(false);
    }
  };

  const check = (id: string, label: string, checked: boolean, set: (v: boolean) => void) => (
    <label htmlFor={id} className="flex items-center gap-2 text-sm">
      <input id={id} type="checkbox" checked={checked} onChange={(e) => set(e.target.checked)} className="rounded" />
      {label}
    </label>
  );

  return (
    <FormDialog title={t("packageDetail.editVersion", { version: version.version })} onClose={onClose}>
      <ErrorLine error={error} />
      <form onSubmit={handleSubmit} className="space-y-4">
        <FormField label={t("packages.installCommand")} htmlFor="ver-install" help={t("packageDetail.fileHint")}>
          <Input id="ver-install" type="text" value={installCommand} onChange={(e) => setInstallCommand(e.target.value)}
            placeholder={t("packageDetail.installCommandPlaceholder")} className="font-mono" />
        </FormField>

        <FormField label={t("packages.uninstallCommand")} htmlFor="ver-uninstall">
          <Input id="ver-uninstall" type="text" value={uninstallCommand} onChange={(e) => setUninstallCommand(e.target.value)}
            placeholder="msiexec /x {productCode} /qn" /* i18n-ignore: command example */ className="font-mono" />
        </FormField>

        <div className="flex flex-wrap gap-x-6 gap-y-2">
          {check("ver-silent", t("packageDetail.silentInstall"), silentInstall, setSilentInstall)}
          {check("ver-admin", t("packageDetail.requiresAdmin"), requiresAdmin, setRequiresAdmin)}
          {check("ver-reboot", t("packageDetail.requiresReboot"), requiresReboot, setRequiresReboot)}
        </div>

        <FormField label={t("packageDetail.releaseNotes")} htmlFor="ver-notes">
          <Textarea id="ver-notes" value={releaseNotes} onChange={(e) => setReleaseNotes(e.target.value)} rows={3}
            placeholder={t("packageDetail.releaseNotesPlaceholder")} />
        </FormField>

        <DialogButtons onClose={onClose} disabled={loading}
          submitLabel={loading ? t("packageDetail.saving") : t("common.save")} />
      </form>
    </FormDialog>
  );
}

function AddVersionDialog({ packageId, onClose, onCreated }: { packageId: string; onClose: () => void; onCreated: () => void }) {
  const { t } = useI18n();
  const [version, setVersion] = useState("");
  const [filename, setFilename] = useState("");
  const [downloadUrl, setDownloadUrl] = useState("");
  const [installCommand, setInstallCommand] = useState("");
  const [sha256Hash, setSha256Hash] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError("");

    try {
      const data = await apiClient.post<Record<string, any>>(`/packages/${packageId}/versions`, {
          version,
          filename,
          downloadUrl: downloadUrl || null,
          installCommand: installCommand || null,
          sha256Hash: sha256Hash || null,
          isLatest: true,
        }, { showErrorToast: false });

      if (!data) {
        throw new Error((data as any)?.detail || t("packageDetail.addVersionFailed"));
      }

      onCreated();
      onClose();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <FormDialog title={t("packageDetail.addVersion")} onClose={onClose}>
      <ErrorLine error={error} />
      <form onSubmit={handleSubmit} className="space-y-4">
        <div className="grid grid-cols-2 gap-4">
          <FormField label={t("packages.version")} htmlFor="new-version" required>
            <Input id="new-version" type="text" value={version} onChange={(e) => setVersion(e.target.value)}
              placeholder={t("packageDetail.versionPlaceholder")} required />
          </FormField>
          <FormField label={t("packageDetail.filename")} htmlFor="new-filename" required>
            <Input id="new-filename" type="text" value={filename} onChange={(e) => setFilename(e.target.value)}
              placeholder={t("packageDetail.filenamePlaceholder")} className="font-mono" required />
          </FormField>
        </div>

        <FormField label={t("packages.downloadUrl")} htmlFor="new-url" required help={t("packageDetail.downloadHint")}>
          <Input id="new-url" type="url" value={downloadUrl} onChange={(e) => setDownloadUrl(e.target.value)}
            placeholder="https://downloads.example.com/app-25.01-x64.msi" /* i18n-ignore: URL example */ className="font-mono" required />
        </FormField>

        <FormField label={t("packages.installCommand")} htmlFor="new-install" help={t("packageDetail.fileHintAuto")}>
          <Input id="new-install" type="text" value={installCommand} onChange={(e) => setInstallCommand(e.target.value)}
            placeholder={t("packageDetail.installCommandExample")} className="font-mono" />
        </FormField>

        <FormField label={t("packageDetail.sha256Hash")} htmlFor="new-sha">
          <Input id="new-sha" type="text" value={sha256Hash} onChange={(e) => setSha256Hash(e.target.value)}
            placeholder={t("packageDetail.sha256Placeholder")} className="font-mono text-xs md:text-xs" />
        </FormField>

        <DialogButtons onClose={onClose} disabled={loading || !version || !filename}
          submitLabel={loading ? t("packageDetail.saving") : t("packageDetail.addVersion")} />
      </form>
    </FormDialog>
  );
}

function AddRuleDialog({ packageId, versionId, onClose, onCreated }: { packageId: string; versionId: string; onClose: () => void; onCreated: () => void }) {
  const { t } = useI18n();
  const [ruleType, setRuleType] = useState("msi");
  const [config, setConfig] = useState<Record<string, any>>({});
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);

    try {
      // the server's message as a toast; the dialog stays open on an error
      const res = await apiClient.richPost(`/packages/${packageId}/versions/${versionId}/rules`, { type: ruleType, config });
      if (res.ok) {
        onCreated();
        onClose();
      }
    } catch (err) {
      console.error("Failed to add rule:", err);
    } finally {
      setLoading(false);
    }
  };

  return (
    <FormDialog title={t("packageDetail.addDetectionRule")} onClose={onClose}>
      <form onSubmit={handleSubmit} className="space-y-4">
        <FormField label={t("packageDetail.ruleType")} htmlFor="rule-type">
          <select id="rule-type" value={ruleType} onChange={(e) => { setRuleType(e.target.value); setConfig({}); }} className={`${SELECT_FIELD} w-full`}>
            <option value="msi">{t("packageDetail.ruleTypes.msi")}</option>
            <option value="registry">{t("packageDetail.ruleTypes.registry")}</option>
            <option value="file">{t("packageDetail.ruleTypes.fileOption")}</option>
            <option value="service">{t("packageDetail.ruleTypes.service")}</option>
          </select>
        </FormField>

        {ruleType === "msi" && (
          <FormField label={t("packageDetail.productCode")} htmlFor="rule-product">
            <Input id="rule-product" type="text" value={config.productCode || ""} onChange={(e) => setConfig({ productCode: e.target.value })}
              placeholder="{xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx}" /* i18n-ignore: GUID format */ className="font-mono" />
          </FormField>
        )}

        {ruleType === "registry" && (
          <>
            <FormField label={t("packageDetail.registryPath")} htmlFor="rule-regpath">
              <Input id="rule-regpath" type="text" value={config.path || ""} onChange={(e) => setConfig({ ...config, path: e.target.value })}
                placeholder="HKLM\SOFTWARE\Vendor\..." /* i18n-ignore: registry path example */ className="font-mono" />
            </FormField>
            <div className="grid grid-cols-2 gap-4">
              <FormField label={t("packageDetail.valueName")} htmlFor="rule-valname">
                <Input id="rule-valname" type="text" value={config.valueName || ""} onChange={(e) => setConfig({ ...config, valueName: e.target.value })}
                  placeholder="Version" /* i18n-ignore: registry value name example */ />
              </FormField>
              <FormField label={t("packageDetail.expectedValue")} htmlFor="rule-value">
                <Input id="rule-value" type="text" value={config.value || ""} onChange={(e) => setConfig({ ...config, value: e.target.value })}
                  placeholder="123.0" />
              </FormField>
            </div>
          </>
        )}

        {ruleType === "file" && (
          <>
            <FormField label={t("packageDetail.filePath")} htmlFor="rule-filepath">
              <Input id="rule-filepath" type="text" value={config.path || ""} onChange={(e) => setConfig({ ...config, path: e.target.value })}
                placeholder="C:\Program Files\App\app.exe" /* i18n-ignore: file path example */ className="font-mono" />
            </FormField>
            <FormField label={t("packageDetail.minVersion")} htmlFor="rule-minver" className="w-48">
              <Input id="rule-minver" type="text" value={config.minVersion || ""} onChange={(e) => setConfig({ ...config, minVersion: e.target.value })}
                placeholder="1.0.0.0" />
            </FormField>
          </>
        )}

        {ruleType === "service" && (
          <FormField label={t("packageDetail.serviceName")} htmlFor="rule-service">
            <Input id="rule-service" type="text" value={config.serviceName || ""} onChange={(e) => setConfig({ serviceName: e.target.value })}
              placeholder="wuauserv" /* i18n-ignore: Windows service name example */ className="font-mono" />
          </FormField>
        )}

        <DialogButtons onClose={onClose} disabled={loading}
          submitLabel={loading ? t("packageDetail.saving") : t("packageDetail.addRule")} />
      </form>
    </FormDialog>
  );
}

export default function PackageDetailPage() {
  const { hasPermission } = useAuth();
  const { t } = useI18n();
  const canWrite = hasPermission("packages:write");
  const params = useParams();
  const packageId = params.id as string;
  
  const [pkg, setPkg] = useState<Package | null>(null);
  const [loading, setLoading] = useState(true);
  const [showAddVersion, setShowAddVersion] = useState(false);
  const [showAddRule, setShowAddRule] = useState<string | null>(null);
  const [showEditPackage, setShowEditPackage] = useState(false);
  const [showEditVersion, setShowEditVersion] = useState<PackageVersion | null>(null);
  const [expandedVersion, setExpandedVersion] = useState<string | null>(null);
  const [versionRules, setVersionRules] = useState<Record<string, DetectionRule[]>>({});

  const fetchPackage = async () => {
    try {
      const data = await apiClient.get<Package>(`/packages/${packageId}`, { showErrorToast: false });
      if (data) {
        setPkg(data);
      }
    } catch (err) {
      console.error("Failed to fetch package:", err);
    } finally {
      setLoading(false);
    }
  };

  const fetchVersionRules = async (versionId: string) => {
    try {
      const data = await apiClient.get<{ detectionRules: DetectionRule[] }>(`/packages/${packageId}/versions/${versionId}`, { showErrorToast: false });
      if (data) {
        setVersionRules((prev) => ({ ...prev, [versionId]: data.detectionRules || [] }));
      }
    } catch (err) {
      console.error("Failed to fetch version rules:", err);
    }
  };

  const toggleVersion = (versionId: string) => {
    if (expandedVersion === versionId) {
      setExpandedVersion(null);
    } else {
      setExpandedVersion(versionId);
      if (!versionRules[versionId]) {
        fetchVersionRules(versionId);
      }
    }
  };

  useEffect(() => {
    fetchPackage();
  }, [packageId]);

  const backLink = (
    <Link href="/packages" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft className="h-4 w-4" aria-hidden="true" />{t("packages.title")}
    </Link>
  );

  if (loading) {
    return <div className="p-6 space-y-2">{backLink}<p className="text-sm text-muted-foreground">{t("common.loading")}</p></div>;
  }

  if (!pkg) {
    return (
      <div className="p-6 space-y-2">
        {backLink}
        <h1 className="text-2xl font-semibold">{t("packageDetail.notFound")}</h1>
      </div>
    );
  }

  const latest = pkg.versions.find((v) => v.isLatest);
  const flags = (ver: PackageVersion) => [
    ver.silentInstall && t("packageDetail.flagSilent"),
    ver.requiresAdmin && t("packageDetail.flagAdmin"),
    ver.requiresReboot && t("packageDetail.flagReboot"),
  ].filter(Boolean).join(" · ");
  const ruleLabel = (type: string) => (RULE_TYPES.includes(type) ? t(`packageDetail.ruleTypes.${type}`) : type);

  return (
    <div className="p-6">
      <div className="max-w-7xl space-y-10">
        <div>
          {backLink}
          {/* Header: name and favourite on one line, the facts in one line below, the action on the right */}
          <div className="mt-2 flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                {pkg.iconUrl && <img src={pkg.iconUrl} alt="" className="size-6 shrink-0" />}
                <h1 className="text-2xl font-semibold min-w-0 wrap-break-word">{pkg.displayName}</h1>
                <FavoriteButton type="package" id={pkg.id} label={pkg.displayName} href={`/packages/${pkg.id}`} />
              </div>
              <p className="mt-1 text-sm text-muted-foreground">
                {[pkg.vendor, pkg.category ? categoryLabel(t, pkg.category) : null, `${pkg.osType} / ${pkg.architecture}`,
                  latest ? t("packageDetail.latestFact", { version: latest.version }) : null,
                ].filter(Boolean).join(" · ")}
              </p>
            </div>
            {canWrite && (
              <Button variant="outline" size="sm" onClick={() => setShowEditPackage(true)}>
                <Pencil aria-hidden="true" />{t("common.edit")}
              </Button>
            )}
          </div>
        </div>

        <Section title={t("packageDetail.details")} icon={PackageIcon}>
          <FactGroups>
            <FactGroup title={t("packageDetail.packageGroup")} items={[
              [t("packagesPage.technicalName"), <span className="font-mono">{pkg.name}</span>],
              [t("packageDetail.homepage"), pkg.homepageUrl ? (
                <a href={pkg.homepageUrl} target="_blank" className="inline-flex items-center gap-1 text-primary hover:underline">
                  {pkg.homepageUrl}<ExternalLink className="size-3.5 shrink-0" aria-hidden="true" />
                </a>
              ) : null],
              [t("packageDetail.created"), pkg.createdAt ? formatDate(pkg.createdAt) : null],
            ]} />
            {pkg.description ? <p className="text-sm text-muted-foreground">{pkg.description}</p> : <div />}
          </FactGroups>
        </Section>

        <Section title={t("packageDetail.versionsCount", { count: formatNumber(pkg.versions.length) })} icon={Layers}
          action={canWrite ? (
            <Button variant="outline" size="sm" onClick={() => setShowAddVersion(true)}>
              <Plus aria-hidden="true" />{t("packageDetail.addVersion")}
            </Button>
          ) : undefined}>
          {pkg.versions.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              {t("packageDetail.noVersions")}{" "}
              {canWrite && (
                <button type="button" className="underline hover:text-foreground" onClick={() => setShowAddVersion(true)}>
                  {t("packageDetail.addFirstVersion")}
                </button>
              )}
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-8"><span className="sr-only">{t("packageDetail.configuration")}</span></TableHead>
                  <TableHead>{t("packages.version")}</TableHead>
                  <TableHead>{t("packageDetail.filename")}</TableHead>
                  <TableHead>{t("packageDetail.released")}</TableHead>
                  <TableHead>{t("packageDetail.flags")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {pkg.versions.map((ver) => {
                  const open = expandedVersion === ver.id;
                  return (
                    <Fragment key={ver.id}>
                      {/* a version opens in place: its configuration and detection rules (loaded when opened) */}
                      <TableRow className="cursor-pointer" aria-expanded={open} onClick={() => toggleVersion(ver.id)}>
                        <TableCell className="text-muted-foreground">
                          {open ? <ChevronDown className="size-4" aria-hidden="true" /> : <ChevronRight className="size-4" aria-hidden="true" />}
                        </TableCell>
                        <TableCell>
                          <span className="font-mono font-medium">{ver.version}</span>
                          {ver.isLatest && <span className="ml-2 text-xs text-green-600 dark:text-green-500">{t("packageDetail.latest")}</span>}
                          {!ver.isActive && <span className="ml-2 text-xs text-muted-foreground">{t("common.inactive")}</span>}
                        </TableCell>
                        <TableCell className="font-mono text-muted-foreground">{ver.filename}</TableCell>
                        <TableCell className="text-muted-foreground">{ver.releaseDate ? formatDate(ver.releaseDate) : "-"}</TableCell>
                        <TableCell className="text-muted-foreground">{flags(ver) || "-"}</TableCell>
                      </TableRow>
                      {open && (
                        <TableRow className="hover:bg-transparent">
                          <TableCell colSpan={5} className="whitespace-normal px-8 pb-6 pt-3">
                            <FactGroups>
                              <div className="min-w-0">
                                <div className="mb-1.5 flex items-center justify-between gap-4">
                                  <h3 className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{t("packageDetail.configuration")}</h3>
                                  {canWrite && (
                                    <Button variant="outline" size="xs" onClick={(e) => { e.stopPropagation(); setShowEditVersion(ver); }}>
                                      <Pencil aria-hidden="true" />{t("common.edit")}
                                    </Button>
                                  )}
                                </div>
                                <Facts items={[
                                  [t("packages.installCommand"), ver.installCommand
                                    ? <code className="font-mono text-xs">{ver.installCommand}</code>
                                    : <span className="text-muted-foreground">{t("packageDetail.notSet")}</span>],
                                  [t("packageDetail.flags"), flags(ver) || <span className="text-muted-foreground">-</span>],
                                  ["SHA256" /* i18n-ignore: hash algorithm name */, ver.sha256Hash ? <code className="font-mono text-xs">{ver.sha256Hash}</code> : null],
                                  [t("packageDetail.releaseNotes"), ver.releaseNotes],
                                ]} />
                              </div>
                              <div className="min-w-0">
                                <div className="mb-1.5 flex items-center justify-between gap-4">
                                  <h3 className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{t("packageDetail.detectionRules")}</h3>
                                  {canWrite && (
                                    <Button variant="outline" size="xs" onClick={(e) => { e.stopPropagation(); setShowAddRule(ver.id); }}>
                                      <Plus aria-hidden="true" />{t("packageDetail.addRule")}
                                    </Button>
                                  )}
                                </div>
                                {versionRules[ver.id]?.length ? (
                                  <Facts wrap items={versionRules[ver.id].map((rule): [string, React.ReactNode] => [
                                    ruleLabel(rule.type),
                                    <code className="font-mono text-xs text-muted-foreground">{JSON.stringify(rule.config)}</code>,
                                  ])} />
                                ) : (
                                  <p className="border-t py-1.5 text-sm text-muted-foreground">{t("packageDetail.noRules")}</p>
                                )}
                              </div>
                            </FactGroups>
                          </TableCell>
                        </TableRow>
                      )}
                    </Fragment>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </Section>
      </div>

      {showAddVersion && (
        <AddVersionDialog
          packageId={packageId}
          onClose={() => setShowAddVersion(false)}
          onCreated={fetchPackage}
        />
      )}

      {showAddRule && (
        <AddRuleDialog
          packageId={packageId}
          versionId={showAddRule}
          onClose={() => setShowAddRule(null)}
          onCreated={() => {
            fetchVersionRules(showAddRule);
            setShowAddRule(null);
          }}
        />
      )}

      {showEditPackage && pkg && (
        <EditPackageDialog
          pkg={pkg}
          onClose={() => setShowEditPackage(false)}
          onUpdated={fetchPackage}
        />
      )}

      {showEditVersion && (
        <EditVersionDialog
          packageId={packageId}
          version={showEditVersion}
          onClose={() => setShowEditVersion(null)}
          onUpdated={fetchPackage}
        />
      )}
    </div>
  );
}
