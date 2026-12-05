"use client";
import { apiClient } from "@/lib/api-client";

import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { LoadingSpinner } from "@/components/ui-components";
import { FavoriteButton } from "@/components/FavoriteButton";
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

/** Icons of the detection rule types; the names are packageDetail.ruleTypes.<type>. */
const ruleTypeIcons: Record<string, string> = {
  msi: "📦",
  registry: "📋",
  file: "📄",
  service: "⚙️",
  script: "📝",
};

const categoryIcons: Record<string, string> = {
  browser: "🌐",
  runtime: "⚙️",
  utility: "🔧",
  security: "🔒",
  office: "📄",
  communication: "💬",
  development: "💻",
  media: "🎬",
};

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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
      <div className="w-full max-w-lg rounded-lg bg-zinc-800 p-6">
        <h2 className="mb-4 text-xl font-bold text-white">✏️ {t("packageDetail.editPackage")}</h2>

        {error && (
          <div className="mb-4 rounded bg-red-500/20 p-3 text-red-400 text-sm">{error}</div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="block text-sm text-zinc-400">{t("packagesPage.displayName")} *</label>
            <input
              type="text"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white"
              required
            />
          </div>

          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className="block text-sm text-zinc-400">{t("packagesPage.vendor")}</label>
              <input
                type="text"
                value={vendor}
                onChange={(e) => setVendor(e.target.value)}
                className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white"
              />
            </div>
            <div>
              <label className="block text-sm text-zinc-400">{t("packagesPage.category")}</label>
              <select
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white"
              >
                <option value="">{t("packagesPage.selectCategory")}</option>
                {PACKAGE_CATEGORIES.map((c) => (
                  <option key={c} value={c}>{`${categoryIcons[c]} ${t(`packagesPage.categoryNames.${c}`)}`}</option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <label className="block text-sm text-zinc-400">{t("packageDetail.homepageUrl")}</label>
            <input
              type="url"
              value={homepageUrl}
              onChange={(e) => setHomepageUrl(e.target.value)}
              placeholder="https://..." /* i18n-ignore: URL example */
              className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white"
            />
          </div>

          <div>
            <label className="block text-sm text-zinc-400">{t("common.description")}</label>
            <textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={3}
              className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white"
            />
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button type="button" onClick={onClose} className="rounded bg-zinc-600 px-4 py-2 text-white hover:bg-zinc-500">
              {t("common.cancel")}
            </button>
            <button
              type="submit"
              disabled={loading || !displayName}
              className="rounded bg-blue-600 px-4 py-2 text-white hover:bg-blue-500 disabled:opacity-50"
            >
              {loading ? t("packageDetail.saving") : t("common.save")}
            </button>
          </div>
        </form>
      </div>
    </div>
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

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
      <div className="w-full max-w-lg rounded-lg bg-zinc-800 p-6">
        <h2 className="mb-4 text-xl font-bold text-white">✏️ {t("packageDetail.editVersion", { version: version.version })}</h2>

        {error && (
          <div className="mb-4 rounded bg-red-500/20 p-3 text-red-400 text-sm">{error}</div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="block text-sm text-zinc-400">{t("packages.installCommand")}</label>
            <input
              type="text"
              value={installCommand}
              onChange={(e) => setInstallCommand(e.target.value)}
              placeholder={t("packageDetail.installCommandPlaceholder")}
              className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white font-mono text-sm"
            />
            <p className="mt-1 text-xs text-zinc-500">{t("packageDetail.fileHint")}</p>
          </div>

          <div>
            <label className="block text-sm text-zinc-400">{t("packages.uninstallCommand")}</label>
            <input
              type="text"
              value={uninstallCommand}
              onChange={(e) => setUninstallCommand(e.target.value)}
              placeholder="msiexec /x {productCode} /qn" /* i18n-ignore: command example */
              className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white font-mono text-sm"
            />
          </div>

          <div className="flex gap-6">
            <label className="flex items-center gap-2 text-sm text-zinc-300">
              <input
                type="checkbox"
                checked={silentInstall}
                onChange={(e) => setSilentInstall(e.target.checked)}
                className="rounded"
              />
              🔇 {t("packageDetail.silentInstall")}
            </label>
            <label className="flex items-center gap-2 text-sm text-zinc-300">
              <input
                type="checkbox"
                checked={requiresAdmin}
                onChange={(e) => setRequiresAdmin(e.target.checked)}
                className="rounded"
              />
              🔐 {t("packageDetail.requiresAdmin")}
            </label>
            <label className="flex items-center gap-2 text-sm text-zinc-300">
              <input
                type="checkbox"
                checked={requiresReboot}
                onChange={(e) => setRequiresReboot(e.target.checked)}
                className="rounded"
              />
              🔄 {t("packageDetail.requiresReboot")}
            </label>
          </div>

          <div>
            <label className="block text-sm text-zinc-400">{t("packageDetail.releaseNotes")}</label>
            <textarea
              value={releaseNotes}
              onChange={(e) => setReleaseNotes(e.target.value)}
              rows={3}
              placeholder={t("packageDetail.releaseNotesPlaceholder")}
              className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white"
            />
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button type="button" onClick={onClose} className="rounded bg-zinc-600 px-4 py-2 text-white hover:bg-zinc-500">
              {t("common.cancel")}
            </button>
            <button
              type="submit"
              disabled={loading}
              className="rounded bg-blue-600 px-4 py-2 text-white hover:bg-blue-500 disabled:opacity-50"
            >
              {loading ? t("packageDetail.saving") : t("common.save")}
            </button>
          </div>
        </form>
      </div>
    </div>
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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
      <div className="w-full max-w-lg rounded-lg bg-zinc-800 p-6">
        <h2 className="mb-4 text-xl font-bold text-white">📦 {t("packageDetail.addVersion")}</h2>

        {error && (
          <div className="mb-4 rounded bg-red-500/20 p-3 text-red-400 text-sm">{error}</div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className="block text-sm text-zinc-400">{t("packages.version")} *</label>
              <input
                type="text"
                value={version}
                onChange={(e) => setVersion(e.target.value)}
                placeholder={t("packageDetail.versionPlaceholder")}
                className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white"
                required
              />
            </div>
            <div>
              <label className="block text-sm text-zinc-400">{t("packageDetail.filename")} *</label>
              <input
                type="text"
                value={filename}
                onChange={(e) => setFilename(e.target.value)}
                placeholder={t("packageDetail.filenamePlaceholder")}
                className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white font-mono text-sm"
                required
              />
            </div>
          </div>

          <div>
            <label className="block text-sm text-zinc-400">{t("packages.downloadUrl")} *</label>
            <input
              type="url"
              value={downloadUrl}
              onChange={(e) => setDownloadUrl(e.target.value)}
              placeholder="https://downloads.example.com/app-25.01-x64.msi" /* i18n-ignore: URL example */
              className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white font-mono text-sm"
              required
            />
            <p className="mt-1 text-xs text-zinc-500">{t("packageDetail.downloadHint")}</p>
          </div>

          <div>
            <label className="block text-sm text-zinc-400">{t("packages.installCommand")}</label>
            <input
              type="text"
              value={installCommand}
              onChange={(e) => setInstallCommand(e.target.value)}
              placeholder={t("packageDetail.installCommandExample")}
              className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white font-mono text-sm"
            />
            <p className="mt-1 text-xs text-zinc-500">{t("packageDetail.fileHintAuto")}</p>
          </div>

          <div>
            <label className="block text-sm text-zinc-400">{t("packageDetail.sha256Hash")}</label>
            <input
              type="text"
              value={sha256Hash}
              onChange={(e) => setSha256Hash(e.target.value)}
              placeholder={t("packageDetail.sha256Placeholder")}
              className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white font-mono text-xs"
            />
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded bg-zinc-600 px-4 py-2 text-white hover:bg-zinc-500"
            >
              {t("common.cancel")}
            </button>
            <button
              type="submit"
              disabled={loading || !version || !filename}
              className="rounded bg-green-600 px-4 py-2 text-white hover:bg-green-500 disabled:opacity-50"
            >
              {loading ? t("packageDetail.saving") : t("packageDetail.addVersion")}
            </button>
          </div>
        </form>
      </div>
    </div>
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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
      <div className="w-full max-w-lg rounded-lg bg-zinc-800 p-6">
        <h2 className="mb-4 text-xl font-bold text-white">🔍 {t("packageDetail.addDetectionRule")}</h2>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="block text-sm text-zinc-400">{t("packageDetail.ruleType")}</label>
            <select
              value={ruleType}
              onChange={(e) => {
                setRuleType(e.target.value);
                setConfig({});
              }}
              className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white"
            >
              <option value="msi">{`${ruleTypeIcons.msi} ${t("packageDetail.ruleTypes.msi")}`}</option>
              <option value="registry">{`${ruleTypeIcons.registry} ${t("packageDetail.ruleTypes.registry")}`}</option>
              <option value="file">{`${ruleTypeIcons.file} ${t("packageDetail.ruleTypes.fileOption")}`}</option>
              <option value="service">{`${ruleTypeIcons.service} ${t("packageDetail.ruleTypes.service")}`}</option>
            </select>
          </div>

          {ruleType === "msi" && (
            <div>
              <label className="block text-sm text-zinc-400">{t("packageDetail.productCode")}</label>
              <input
                type="text"
                value={config.productCode || ""}
                onChange={(e) => setConfig({ productCode: e.target.value })}
                placeholder="{xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx}" /* i18n-ignore: GUID format */
                className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white font-mono"
              />
            </div>
          )}

          {ruleType === "registry" && (
            <>
              <div>
                <label className="block text-sm text-zinc-400">{t("packageDetail.registryPath")}</label>
                <input
                  type="text"
                  value={config.path || ""}
                  onChange={(e) => setConfig({ ...config, path: e.target.value })}
                  placeholder="HKLM\SOFTWARE\Vendor\..." /* i18n-ignore: registry path example */
                  className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white font-mono text-sm"
                />
              </div>
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-sm text-zinc-400">{t("packageDetail.valueName")}</label>
                  <input
                    type="text"
                    value={config.valueName || ""}
                    onChange={(e) => setConfig({ ...config, valueName: e.target.value })}
                    placeholder="Version" /* i18n-ignore: registry value name example */
                    className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white"
                  />
                </div>
                <div>
                  <label className="block text-sm text-zinc-400">{t("packageDetail.expectedValue")}</label>
                  <input
                    type="text"
                    value={config.value || ""}
                    onChange={(e) => setConfig({ ...config, value: e.target.value })}
                    placeholder="123.0"
                    className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white"
                  />
                </div>
              </div>
            </>
          )}

          {ruleType === "file" && (
            <>
              <div>
                <label className="block text-sm text-zinc-400">{t("packageDetail.filePath")}</label>
                <input
                  type="text"
                  value={config.path || ""}
                  onChange={(e) => setConfig({ ...config, path: e.target.value })}
                  placeholder="C:\Program Files\App\app.exe" /* i18n-ignore: file path example */
                  className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white font-mono text-sm"
                />
              </div>
              <div>
                <label className="block text-sm text-zinc-400">{t("packageDetail.minVersion")}</label>
                <input
                  type="text"
                  value={config.minVersion || ""}
                  onChange={(e) => setConfig({ ...config, minVersion: e.target.value })}
                  placeholder="1.0.0.0"
                  className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white"
                />
              </div>
            </>
          )}

          {ruleType === "service" && (
            <div>
              <label className="block text-sm text-zinc-400">{t("packageDetail.serviceName")}</label>
              <input
                type="text"
                value={config.serviceName || ""}
                onChange={(e) => setConfig({ serviceName: e.target.value })}
                placeholder="wuauserv" /* i18n-ignore: Windows service name example */
                className="mt-1 w-full rounded bg-zinc-700 px-3 py-2 text-white font-mono"
              />
            </div>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <button type="button" onClick={onClose} className="rounded bg-zinc-600 px-4 py-2 text-white hover:bg-zinc-500">
              {t("common.cancel")}
            </button>
            <button type="submit" disabled={loading} className="rounded bg-blue-600 px-4 py-2 text-white hover:bg-blue-500 disabled:opacity-50">
              {loading ? t("packageDetail.saving") : t("packageDetail.addRule")}
            </button>
          </div>
        </form>
      </div>
    </div>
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

  if (loading) {
    return (
      <div className="min-h-screen bg-zinc-900 flex items-center justify-center">
        <LoadingSpinner size="lg" />
      </div>
    );
  }

  if (!pkg) {
    return (
      <div className="min-h-screen bg-zinc-900 p-6">
        <div className="mx-auto max-w-5xl">
<div className="text-center py-12">
            <div className="text-6xl mb-4">❌</div>
            <h1 className="text-xl font-bold text-white">{t("packageDetail.notFound")}</h1>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-zinc-900 p-6">
      <div className="mx-auto max-w-5xl">
        {/* Breadcrumb */}
{/* Header */}
        <div className="mb-6">
          <Link href="/packages" className="text-zinc-400 hover:text-white text-sm">
            ← {t("packages.title")}
          </Link>
        </div>

        <div className="flex items-start gap-6 mb-8">
          <div className="flex h-20 w-20 shrink-0 items-center justify-center rounded-xl bg-zinc-800 text-4xl">
            {pkg.iconUrl ? <img src={pkg.iconUrl} alt="" className="h-12 w-12" /> : "📦"}
          </div>
          <div className="flex-1">
            <div className="flex items-start justify-between">
              <div>
                <div className="flex items-center gap-2">
                  <h1 className="text-3xl font-bold text-white">{pkg.displayName}</h1>
                  <FavoriteButton
                    type="package"
                    id={pkg.id}
                    label={pkg.displayName}
                    href={`/packages/${pkg.id}`}
                  />
                </div>
                {pkg.vendor && <p className="text-zinc-400 mt-1">{pkg.vendor}</p>}
              </div>
              {canWrite && (
                <button
                  onClick={() => setShowEditPackage(true)}
                  className="rounded bg-zinc-700 px-3 py-1.5 text-sm text-white hover:bg-zinc-600"
                >
                  ✏️ {t("common.edit")}
                </button>
              )}
            </div>
            {pkg.description && <p className="text-zinc-300 mt-2">{pkg.description}</p>}
            
            <div className="flex gap-2 mt-3">
              {pkg.category && (
                <span className="rounded-full bg-zinc-700 px-3 py-1 text-sm text-zinc-300">
                  {categoryLabel(t, pkg.category)}
                </span>
              )}
              <span className="rounded-full bg-zinc-700 px-3 py-1 text-sm text-zinc-300">
                {pkg.osType} / {pkg.architecture}
              </span>
              {pkg.homepageUrl && (
                <a href={pkg.homepageUrl} target="_blank" className="rounded-full bg-blue-600/20 px-3 py-1 text-sm text-blue-400 hover:bg-blue-600/30">
                  🔗 {t("packageDetail.homepage")}
                </a>
              )}
            </div>
          </div>
        </div>

        {/* Versions */}
        <div className="rounded-lg bg-zinc-800 p-6">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-xl font-semibold text-white">📦 {t("packageDetail.versionsCount", { count: formatNumber(pkg.versions.length) })}</h2>
            {canWrite && (
              <button
                onClick={() => setShowAddVersion(true)}
                className="rounded bg-green-600 px-3 py-1.5 text-sm text-white hover:bg-green-500"
              >
                + {t("packageDetail.addVersion")}
              </button>
            )}
          </div>

          {pkg.versions.length === 0 ? (
            <div className="text-center py-8 text-zinc-400">
              <p>{t("packageDetail.noVersions")}</p>
              {canWrite && (
                <button
                  onClick={() => setShowAddVersion(true)}
                  className="mt-3 text-green-400 hover:underline"
                >
                  {t("packageDetail.addFirstVersion")} →
                </button>
              )}
            </div>
          ) : (
            <div className="space-y-3">
              {pkg.versions.map((ver) => (
                <div key={ver.id} className="rounded-lg bg-zinc-700/50">
                  <div
                    className="flex items-center justify-between p-4 cursor-pointer hover:bg-zinc-700/70"
                    onClick={() => toggleVersion(ver.id)}
                  >
                    <div className="flex items-center gap-3">
                      <span className="font-mono text-white">v{ver.version}</span>
                      {ver.isLatest && (
                        <span className="rounded bg-green-600/30 px-2 py-0.5 text-xs text-green-400">
                          {t("packageDetail.latest")}
                        </span>
                      )}
                      {!ver.isActive && (
                        <span className="rounded bg-zinc-600 px-2 py-0.5 text-xs text-zinc-400">
                          {t("common.inactive")}
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-4 text-sm text-zinc-400">
                      <span>{ver.filename}</span>
                      {ver.releaseDate && <span>{formatDate(ver.releaseDate)}</span>}
                      <span>{expandedVersion === ver.id ? "▲" : "▼"}</span>
                    </div>
                  </div>

                  {expandedVersion === ver.id && (
                    <div className="border-t border-zinc-600 p-4 space-y-4">
                      {/* Version Details */}
                      <div className="flex items-center justify-between">
                        <h4 className="text-sm font-medium text-zinc-300">⚙️ {t("packageDetail.configuration")}</h4>
                        {canWrite && (
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              setShowEditVersion(ver);
                            }}
                            className="text-xs text-blue-400 hover:underline"
                          >
                            ✏️ {t("common.edit")}
                          </button>
                        )}
                      </div>
                      <div className="grid grid-cols-2 gap-4 text-sm">
                        <div>
                          <span className="text-zinc-400">{t("packages.installCommand")}:</span>
                          <code className="ml-2 text-green-400">{ver.installCommand || t("packageDetail.notSet")}</code>
                        </div>
                        <div>
                          <span className="text-zinc-400">{t("packageDetail.flags")}:</span>
                          <span className="ml-2 text-white">
                            {[
                              ver.silentInstall && `🔇 ${t("packageDetail.flagSilent")}`,
                              ver.requiresAdmin && `🔐 ${t("packageDetail.flagAdmin")}`,
                              ver.requiresReboot && `🔄 ${t("packageDetail.flagReboot")}`,
                            ].filter(Boolean).join(" ")}
                          </span>
                        </div>
                        {ver.sha256Hash && (
                          <div className="col-span-2">
                            <span className="text-zinc-400">SHA256:{/* i18n-ignore: hash algorithm name */}</span>
                            <code className="ml-2 text-xs text-zinc-300 break-all">{ver.sha256Hash}</code>
                          </div>
                        )}
                      </div>

                      {/* Detection Rules */}
                      <div>
                        <div className="flex items-center justify-between mb-2">
                          <h4 className="text-sm font-medium text-zinc-300">🔍 {t("packageDetail.detectionRules")}</h4>
                          {canWrite && (
                            <button
                              onClick={(e) => {
                                e.stopPropagation();
                                setShowAddRule(ver.id);
                              }}
                              className="text-xs text-blue-400 hover:underline"
                            >
                              + {t("packageDetail.addRule")}
                            </button>
                          )}
                        </div>

                        {versionRules[ver.id]?.length ? (
                          <div className="space-y-2">
                            {versionRules[ver.id].map((rule) => (
                              <div key={rule.id} className="flex items-center gap-2 rounded bg-zinc-600/50 px-3 py-2 text-sm">
                                <span>{ruleTypeIcons[rule.type] ? `${ruleTypeIcons[rule.type]} ${t(`packageDetail.ruleTypes.${rule.type}`)}` : rule.type}</span>
                                <code className="text-xs text-zinc-400">{JSON.stringify(rule.config)}</code>
                              </div>
                            ))}
                          </div>
                        ) : (
                          <p className="text-sm text-zinc-500">{t("packageDetail.noRules")}</p>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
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
