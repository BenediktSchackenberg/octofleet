'use client';
import { apiClient } from "@/lib/api-client";

import { useState, useEffect, useCallback } from 'react';
import Link from 'next/link';
import { API_URL } from '@/lib/api-config';
import { PageHeader } from "@/components/ui/PageHeader";
import { copyText } from "@/lib/clipboard";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { formatNumber } from "@/lib/format";




interface RepoFile {
  id: string;
  filename: string;
  displayName: string;
  version: string | null;
  type: string;
  category: string | null;
  sha256: string;
  size: number;
  downloads: number;
  downloadUrl: string;
}

interface RepoStats {
  totalFiles: number;
  totalSize: number;
  totalSizeFormatted: string;
  totalDownloads: number;
  byType: Array<{ type: string; count: number; size: number }>;
}

export default function RepoPage() {
  const { hasPermission } = useAuth();
  const { t } = useI18n();
  const canWrite = hasPermission("packages:write");
  const [files, setFiles] = useState<RepoFile[]>([]);
  const [stats, setStats] = useState<RepoStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [searchQuery, setSearchQuery] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [categoryFilter, setCategoryFilter] = useState('');
  const [showUploadModal, setShowUploadModal] = useState(false);
  const [showCacheModal, setShowCacheModal] = useState(false);
  const [uploading, setUploading] = useState(false);

  const fetchFiles = useCallback(async () => {
    try {
      const params = new URLSearchParams();
      if (searchQuery) params.append('search', searchQuery);
      if (typeFilter) params.append('file_type', typeFilter);
      if (categoryFilter) params.append('category', categoryFilter);
      
      const data = await apiClient.get<{ files: RepoFile[] }>(`/repo/files?${params}`, { showErrorToast: false });
      if (data) {
        setFiles(data.files || []);
      }
    } catch (err) {
      console.error('Failed to fetch files:', err);
    }
  }, [searchQuery, typeFilter, categoryFilter]);

  const fetchStats = async () => {
    try {
      const res = await apiClient.get<RepoStats>(`/repo/stats`, { showErrorToast: false });
      if (res) {
        setStats(res);
      }
    } catch (err) {
      console.error('Failed to fetch stats:', err);
    }
  };

  // the statistics once; the file list in the effect below (it ran here as well, on every keystroke: two requests)
  useEffect(() => {
    void fetchStats();
  }, []);

  // the file list: right away on load and for a filter, 300 ms after the last keystroke in the search
  useEffect(() => {
    const timer = setTimeout(() => { void fetchFiles().finally(() => setLoading(false)); }, searchQuery ? 300 : 0);
    return () => clearTimeout(timer);
  }, [searchQuery, typeFilter, categoryFilter, fetchFiles]);

  const formatSize = (bytes: number) => {
    const two = { minimumFractionDigits: 2, maximumFractionDigits: 2 };
    if (bytes >= 1024 * 1024 * 1024) return `${formatNumber(bytes / 1024 / 1024 / 1024, two)} GB`;
    if (bytes >= 1024 * 1024) return `${formatNumber(bytes / 1024 / 1024, two)} MB`;
    if (bytes >= 1024) return `${formatNumber(bytes / 1024, two)} KB`;
    return `${formatNumber(bytes)} B`;
  };

  const handleUpload = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setUploading(true);
    
    const form = e.currentTarget;
    const formData = new FormData(form);
    
    try {
      // multipart: the browser sets the Content-Type with the boundary (apiClient.post would send JSON)
      const res = await apiClient.request(`/repo/upload`, { method: 'POST', body: formData, showErrorToast: false });

      if (!res.ok) throw new Error(res.error || t('packagesPage.unknownError'));
      
      setShowUploadModal(false);
      fetchFiles();
      fetchStats();
      form.reset();
    } catch (err) {
      alert(t('repoPage.uploadFailed', { error: err instanceof Error ? err.message : t('packagesPage.unknownError') }));
    } finally {
      setUploading(false);
    }
  };

  const handleCache = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setUploading(true);
    
    const form = e.currentTarget;
    const formData = new FormData(form);
    const data = {
      url: formData.get('url'),
      display_name: formData.get('display_name'),
      version: formData.get('version'),
      category: formData.get('category')
    };
    
    try {
      const res = await apiClient.post(`/repo/cache`, data, { showErrorToast: false });
      
      if (!res) {
        throw new Error(t('packagesPage.unknownError'));
      }
      
      setShowCacheModal(false);
      fetchFiles();
      fetchStats();
      form.reset();
    } catch (err) {
      alert(t('repoPage.cacheFailed', { error: err instanceof Error ? err.message : t('packagesPage.unknownError') }));
    } finally {
      setUploading(false);
    }
  };

  const handleDelete = async (id: string, filename: string) => {
    if (!confirm(t('repoPage.deleteConfirm', { name: filename }))) return;
    
    try {
      const res = await apiClient.delete(`/repo/files/${id}`, { showErrorToast: false });
      if (res) {
        fetchFiles();
        fetchStats();
      }
    } catch (err) {
      alert(t('repoPage.deleteFailed'));
    }
  };

  const getTypeIcon = (type: string) => {
    const icons: Record<string, string> = {
      'msi': '📦',
      'exe': '⚙️',
      'ps1': '📜',
      'script': '📜',
      'sql-cu': '🗄️',
      'zip': '🗜️',
      'cab': '📁',
      'other': '📄'
    };
    return icons[type] || '📄';
  };

  if (loading) {
    return (
      <div className="min-h-screen bg-muted/50 flex items-center justify-center">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-blue-600"></div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-muted/50 p-6">
      <div className="max-w-7xl mx-auto space-y-6">
        {/* Header */}
        <PageHeader
          title={`📦 ${t("repoPage.title")}`}
          description={t("repoPage.description")}
          actions={canWrite ? (
            <div className="flex gap-3">
              <button
                onClick={() => setShowCacheModal(true)}
                className="px-4 py-2 bg-purple-600 text-white rounded-lg hover:bg-purple-700 flex items-center gap-2"
              >
                🔗 {t("repoPage.cacheUrl")}
              </button>
              <button
                onClick={() => setShowUploadModal(true)}
                className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 flex items-center gap-2"
              >
                ⬆️ {t("repoPage.upload")}
              </button>
            </div>
          ) : undefined}
        />

        {/* Stats Cards */}
        {stats && (
          <div className="grid grid-cols-4 gap-4">
            <div className="bg-card rounded-xl shadow p-6">
              <div className="text-3xl font-bold">{formatNumber(stats.totalFiles)}</div>
              <div className="text-muted-foreground">{t("repoPage.totalFiles")}</div>
            </div>
            <div className="bg-card rounded-xl shadow p-6">
              <div className="text-3xl font-bold">{stats.totalSizeFormatted}</div>
              <div className="text-muted-foreground">{t("repoPage.totalSize")}</div>
            </div>
            <div className="bg-card rounded-xl shadow p-6">
              <div className="text-3xl font-bold">{formatNumber(stats.totalDownloads)}</div>
              <div className="text-muted-foreground">{t("repoPage.downloads")}</div>
            </div>
            <div className="bg-card rounded-xl shadow p-6">
              <div className="flex gap-2 flex-wrap">
                {stats.byType.map(bt => (
                  <span key={bt.type} className="px-2 py-1 bg-muted rounded text-sm">
                    {getTypeIcon(bt.type)} {formatNumber(bt.count)}
                  </span>
                ))}
              </div>
              <div className="text-muted-foreground mt-2">{t("repoPage.byType")}</div>
            </div>
          </div>
        )}

        {/* Filters */}
        <div className="flex gap-4">
          <input
            type="text"
            placeholder={`🔍 ${t("repoPage.searchPlaceholder")}`}
            value={searchQuery}
            onChange={e => setSearchQuery(e.target.value)}
            className="flex-1 border rounded-lg px-4 py-2"
          />
          <select
            value={typeFilter}
            onChange={e => setTypeFilter(e.target.value)}
            className="border rounded-lg px-4 py-2"
          >
            <option value="">{t("repoPage.allTypes")}</option>
            <option value="msi">📦 MSI{/* i18n-ignore: file type name */}</option>
            <option value="exe">⚙️ EXE{/* i18n-ignore: file type name */}</option>
            <option value="ps1">📜 PowerShell{/* i18n-ignore: product name */}</option>
            <option value="sql-cu">🗄️ SQL CU{/* i18n-ignore: file type name */}</option>
            <option value="zip">🗜️ ZIP{/* i18n-ignore: file type name */}</option>
            <option value="other">{`📄 ${t("repoPage.otherType")}`}</option>
          </select>
          <input
            type="text"
            placeholder={t("repoPage.categoryPlaceholder")}
            value={categoryFilter}
            onChange={e => setCategoryFilter(e.target.value)}
            className="border rounded-lg px-4 py-2 w-40"
          />
        </div>

        {/* Files Table */}
        <div className="bg-card rounded-xl shadow overflow-hidden">
          <table className="min-w-full divide-y divide-border">
            <thead className="bg-muted/50">
              <tr>
                <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{t("repoPage.file")}</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{t("repoPage.type")}</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{t("packages.version")}</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{t("repoPage.size")}</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{t("repoPage.downloads")}</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{t("common.actions")}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {files.map(file => (
                <tr key={file.id} className="hover:bg-muted/50">
                  <td className="px-6 py-4">
                    <div className="font-medium">{file.displayName}</div>
                    <div className="text-sm text-muted-foreground">{file.filename}</div>
                    {file.category && (
                      <span className="text-xs px-2 py-0.5 bg-blue-500/20 text-blue-400 rounded">
                        {file.category}
                      </span>
                    )}
                  </td>
                  <td className="px-6 py-4">
                    <span className="text-lg">{getTypeIcon(file.type)}</span>
                    <span className="ml-2 text-sm text-muted-foreground">{file.type.toUpperCase()}</span>
                  </td>
                  <td className="px-6 py-4 text-sm text-muted-foreground">{file.version || '-'}</td>
                  <td className="px-6 py-4 text-sm text-muted-foreground">{formatSize(file.size)}</td>
                  <td className="px-6 py-4 text-sm text-muted-foreground">{formatNumber(file.downloads)}</td>
                  <td className="px-6 py-4">
                    <div className="flex gap-2">
                      <a
                        href={`${API_URL}${file.downloadUrl}`}
                        className="text-blue-400 hover:underline text-sm"
                        download
                      >
                        ⬇️ {t("repoPage.download")}
                      </a>
                      <button
                        onClick={() => void copyText(`${API_URL}${file.downloadUrl}`)}
                        className="text-muted-foreground hover:text-foreground text-sm"
                      >
                        📋 {t("repoPage.copyUrl")}
                      </button>
                      {canWrite && (
                        <button
                          onClick={() => handleDelete(file.id, file.filename)}
                          title={t("common.delete")}
                          aria-label={t("common.delete")}
                          className="text-red-400 hover:text-red-700 text-sm"
                        >
                          🗑️
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
              {files.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-6 py-12 text-center text-muted-foreground">
                    {t("repoPage.empty")}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Upload Modal */}
      {showUploadModal && (
        <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50">
          <div className="bg-card rounded-xl shadow-xl w-full max-w-lg p-6">
            <h2 className="text-xl font-semibold mb-4">⬆️ {t("repoPage.uploadFile")}</h2>
            <form onSubmit={handleUpload} className="space-y-4">
              <div>
                <label className="block text-sm font-medium mb-1">{t("repoPage.file")} *</label>
                <input
                  type="file"
                  name="file"
                  required
                  className="w-full border rounded-lg px-3 py-2"
                />
              </div>
              <div>
                <label className="block text-sm font-medium mb-1">{t("packagesPage.displayName")}</label>
                <input
                  type="text"
                  name="display_name"
                  placeholder={t("repoPage.displayNamePlaceholder")}
                  className="w-full border rounded-lg px-3 py-2"
                />
              </div>
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-sm font-medium mb-1">{t("packages.version")}</label>
                  <input
                    type="text"
                    name="version"
                    placeholder="1.0.0"
                    className="w-full border rounded-lg px-3 py-2"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">{t("packagesPage.category")}</label>
                  <input
                    type="text"
                    name="category"
                    placeholder="sql-updates" /* i18n-ignore: category example */
                    className="w-full border rounded-lg px-3 py-2"
                  />
                </div>
              </div>
              <div className="flex justify-end gap-3 mt-6">
                <button
                  type="button"
                  onClick={() => setShowUploadModal(false)}
                  className="px-4 py-2 text-muted-foreground hover:bg-muted rounded-lg"
                >
                  {t("common.cancel")}
                </button>
                <button
                  type="submit"
                  disabled={uploading}
                  className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:opacity-50"
                >
                  {uploading ? t("repoPage.uploading") : t("repoPage.upload")}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Cache Modal */}
      {showCacheModal && (
        <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50">
          <div className="bg-card rounded-xl shadow-xl w-full max-w-lg p-6">
            <h2 className="text-xl font-semibold mb-4">🔗 {t("repoPage.cacheTitle")}</h2>
            <form onSubmit={handleCache} className="space-y-4">
              <div>
                <label className="block text-sm font-medium mb-1">{t("repoPage.url")} *</label>
                <input
                  type="url"
                  name="url"
                  required
                  placeholder="https://downloads.example.com/..." /* i18n-ignore: URL example */
                  className="w-full border rounded-lg px-3 py-2"
                />
              </div>
              <div>
                <label className="block text-sm font-medium mb-1">{t("packagesPage.displayName")}</label>
                <input
                  type="text"
                  name="display_name"
                  placeholder="SQL Server 2022 CU15" /* i18n-ignore: product name example */
                  className="w-full border rounded-lg px-3 py-2"
                />
              </div>
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-sm font-medium mb-1">{t("packages.version")}</label>
                  <input
                    type="text"
                    name="version"
                    placeholder="CU15"
                    className="w-full border rounded-lg px-3 py-2"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">{t("packagesPage.category")}</label>
                  <input
                    type="text"
                    name="category"
                    placeholder="sql-cu" /* i18n-ignore: category example */
                    className="w-full border rounded-lg px-3 py-2"
                  />
                </div>
              </div>
              <p className="text-sm text-muted-foreground">
                {t("repoPage.cacheHint")}
              </p>
              <div className="flex justify-end gap-3 mt-6">
                <button
                  type="button"
                  onClick={() => setShowCacheModal(false)}
                  className="px-4 py-2 text-muted-foreground hover:bg-muted rounded-lg"
                >
                  {t("common.cancel")}
                </button>
                <button
                  type="submit"
                  disabled={uploading}
                  className="px-4 py-2 bg-purple-600 text-white rounded-lg hover:bg-purple-700 disabled:opacity-50"
                >
                  {uploading ? t("repoPage.caching") : t("repoPage.cacheFile")}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
