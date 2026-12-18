'use client';
import { apiClient } from "@/lib/api-client";

import { useState, useEffect, useCallback } from 'react';
import { API_URL } from '@/lib/api-config';
import { Archive, Copy, Download, Link2, Trash2, Upload } from "lucide-react";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SearchInput } from "@/components/ui/search-input";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { copyText } from "@/lib/clipboard";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { toast } from "sonner";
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
  const { confirm, dialog } = useConfirm();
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
      toast.error(t('repoPage.uploadFailed', { error: err instanceof Error ? err.message : t('packagesPage.unknownError') }));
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
      const res = await apiClient.richPost(`/repo/cache`, data, { showErrorToast: false });
      
      if (!res.ok) {
        throw new Error(res.error || t('packagesPage.unknownError'));
      }
      
      setShowCacheModal(false);
      fetchFiles();
      fetchStats();
      form.reset();
    } catch (err) {
      toast.error(t('repoPage.cacheFailed', { error: err instanceof Error ? err.message : t('packagesPage.unknownError') }));
    } finally {
      setUploading(false);
    }
  };

  const handleDelete = async (id: string, filename: string) => {
    if (!(await confirm({ title: t('repoPage.deleteConfirm', { name: filename }), confirmLabel: t('common.delete'),
      tone: 'danger', testId: 'repo-delete-confirm' }))) return;
    
    const res = await apiClient.request(`/repo/files/${id}`, { method: 'DELETE', showErrorToast: false });
    if (res.ok) {
      fetchFiles();
      fetchStats();
    } else {
      toast.error(t('repoPage.deleteFailed'), { description: res.error ?? undefined });
    }
  };

  // the file types of the filter; the names are product and format names, not translated
  const TYPES: Array<[string, string]> = [
    ['msi', 'MSI'], ['exe', 'EXE'], ['ps1', 'PowerShell'], ['sql-cu', 'SQL CU'], ['zip', 'ZIP'], // i18n-ignore: file type names
  ];
  const typeName = (type: string) => TYPES.find(([value]) => value === type)?.[1] ?? (type === 'other' ? t("repoPage.otherType") : type.toUpperCase());

  if (loading) {
    return <div className="p-6"><p className="text-sm text-muted-foreground">{t("common.loading")}</p></div>;
  }

  return (
    <div className="p-6">
      {dialog}
      <div className="max-w-7xl">
        <PageHeader
          title={t("repoPage.title")}
          description={t("repoPage.description")}
          icon={Archive}
          actions={canWrite ? (
            <>
              <Button size="sm" variant="outline" onClick={() => setShowCacheModal(true)}>
                <Link2 aria-hidden="true" />{t("repoPage.cacheUrl")}
              </Button>
              <Button size="sm" onClick={() => setShowUploadModal(true)}>
                <Upload aria-hidden="true" />{t("repoPage.upload")}
              </Button>
            </>
          ) : undefined}
        />

        {/* The repository's numbers as one line of facts (they were four tiles) */}
        {stats && (
          <p className="-mt-3 mb-5 text-sm text-muted-foreground" data-testid="repo-stats">
            {[
              `${t("repoPage.totalFiles")}: ${formatNumber(stats.totalFiles)}`,
              `${t("repoPage.totalSize")}: ${stats.totalSizeFormatted}`,
              `${t("repoPage.downloads")}: ${formatNumber(stats.totalDownloads)}`,
              stats.byType.length > 0 ? `${t("repoPage.byType")}: ${stats.byType.map(bt => `${typeName(bt.type)} ${formatNumber(bt.count)}`).join(', ')}` : null,
            ].filter(Boolean).join(' · ')}
          </p>
        )}

        {/* One filter row */}
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <SearchInput value={searchQuery} onChange={setSearchQuery} label={t("repoPage.searchPlaceholder")} className="w-72" testId="repo-search" />
          <select value={typeFilter} onChange={e => setTypeFilter(e.target.value)} aria-label={t("repoPage.type")} className={`${SELECT_FIELD} w-40`}>
            <option value="">{t("repoPage.allTypes")}</option>
            {TYPES.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
            <option value="other">{t("repoPage.otherType")}</option>
          </select>
          <Input
            type="text"
            placeholder={t("repoPage.categoryPlaceholder")}
            aria-label={t("packagesPage.category")}
            value={categoryFilter}
            onChange={e => setCategoryFilter(e.target.value)}
            className="h-9 w-40"
          />
        </div>

        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>{t("repoPage.file")}</TableHead>
              <TableHead>{t("repoPage.type")}</TableHead>
              <TableHead>{t("packages.version")}</TableHead>
              <TableHead className="text-right">{t("repoPage.size")}</TableHead>
              <TableHead className="text-right">{t("repoPage.downloads")}</TableHead>
              <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {files.map(file => (
              <TableRow key={file.id}>
                <TableCell className="max-w-[420px]">
                  <div className="truncate font-medium" title={file.displayName}>{file.displayName}</div>
                  <div className="truncate text-xs text-muted-foreground" title={file.filename}>
                    <span className="font-mono">{file.filename}</span>{file.category && <> · {file.category}</>}
                  </div>
                </TableCell>
                <TableCell>{typeName(file.type)}</TableCell>
                <TableCell className="text-muted-foreground">{file.version || '-'}</TableCell>
                <TableCell className="text-right tabular-nums text-muted-foreground">{formatSize(file.size)}</TableCell>
                <TableCell className="text-right tabular-nums text-muted-foreground">{formatNumber(file.downloads)}</TableCell>
                <TableCell className="text-right">
                  <div className="flex justify-end gap-2">
                    <a
                      href={`${API_URL}${file.downloadUrl}`}
                      className={buttonVariants({ variant: 'outline', size: 'sm' })}
                      download
                    >
                      <Download aria-hidden="true" />{t("repoPage.download")}
                    </a>
                    <Button size="sm" variant="outline" onClick={() => void copyText(`${API_URL}${file.downloadUrl}`)}>
                      <Copy aria-hidden="true" />{t("repoPage.copyUrl")}
                    </Button>
                    {canWrite && (
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => handleDelete(file.id, file.filename)}
                        title={t("common.delete")}
                        aria-label={t("common.delete")}
                        className="text-red-600 dark:text-red-500"
                      >
                        <Trash2 aria-hidden="true" />
                      </Button>
                    )}
                  </div>
                </TableCell>
              </TableRow>
            ))}
            {files.length === 0 && (
              // Empty is one line (the column headers stay: they say what the list holds)
              <TableRow className="hover:bg-transparent">
                <TableCell colSpan={6} className="py-3 text-muted-foreground">
                  {t("repoPage.empty")}
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>

      {/* Upload */}
      <Dialog open={showUploadModal} onOpenChange={setShowUploadModal}>
        <DialogContent className="max-w-lg">
          <DialogHeader><DialogTitle>{t("repoPage.uploadFile")}</DialogTitle></DialogHeader>
          <form onSubmit={handleUpload} className="space-y-4">
            <FormField label={t("repoPage.file")} htmlFor="upload-file" required>
              <Input id="upload-file" type="file" name="file" required className="h-auto py-1.5" />
            </FormField>
            <FormField label={t("packagesPage.displayName")} htmlFor="upload-name">
              <Input id="upload-name" type="text" name="display_name" placeholder={t("repoPage.displayNamePlaceholder")} />
            </FormField>
            <div className="grid grid-cols-2 gap-4">
              <FormField label={t("packages.version")} htmlFor="upload-version">
                <Input id="upload-version" type="text" name="version" placeholder="1.0.0" />
              </FormField>
              <FormField label={t("packagesPage.category")} htmlFor="upload-category">
                <Input id="upload-category" type="text" name="category" placeholder="sql-updates" /* i18n-ignore: category example */ />
              </FormField>
            </div>
            <DialogFooter className="gap-2 pt-2">
              <Button type="button" variant="outline" onClick={() => setShowUploadModal(false)}>{t("common.cancel")}</Button>
              <Button type="submit" disabled={uploading}>{uploading ? t("repoPage.uploading") : t("repoPage.upload")}</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      {/* Cache a URL */}
      <Dialog open={showCacheModal} onOpenChange={setShowCacheModal}>
        <DialogContent className="max-w-lg">
          <DialogHeader><DialogTitle>{t("repoPage.cacheTitle")}</DialogTitle></DialogHeader>
          <form onSubmit={handleCache} className="space-y-4">
            <FormField label={t("repoPage.url")} htmlFor="cache-url" required help={t("repoPage.cacheHint")}>
              <Input id="cache-url" type="url" name="url" required placeholder="https://downloads.example.com/..." /* i18n-ignore: URL example */ />
            </FormField>
            <FormField label={t("packagesPage.displayName")} htmlFor="cache-name">
              <Input id="cache-name" type="text" name="display_name" placeholder="SQL Server 2022 CU15" /* i18n-ignore: product name example */ />
            </FormField>
            <div className="grid grid-cols-2 gap-4">
              <FormField label={t("packages.version")} htmlFor="cache-version">
                <Input id="cache-version" type="text" name="version" placeholder="CU15" />
              </FormField>
              <FormField label={t("packagesPage.category")} htmlFor="cache-category">
                <Input id="cache-category" type="text" name="category" placeholder="sql-cu" /* i18n-ignore: category example */ />
              </FormField>
            </div>
            <DialogFooter className="gap-2 pt-2">
              <Button type="button" variant="outline" onClick={() => setShowCacheModal(false)}>{t("common.cancel")}</Button>
              <Button type="submit" disabled={uploading}>{uploading ? t("repoPage.caching") : t("repoPage.cacheFile")}</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
