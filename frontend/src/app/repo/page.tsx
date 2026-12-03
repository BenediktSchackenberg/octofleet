'use client';
import { apiClient } from "@/lib/api-client";

import { useState, useEffect, useCallback } from 'react';
import Link from 'next/link';
import { API_URL } from '@/lib/api-config';
import { PageHeader } from "@/components/ui/PageHeader";
import { copyText } from "@/lib/clipboard";
import { useAuth } from "@/lib/auth-context";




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
    if (bytes >= 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024 / 1024).toFixed(2)} GB`;
    if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
    if (bytes >= 1024) return `${(bytes / 1024).toFixed(2)} KB`;
    return `${bytes} B`;
  };

  const handleUpload = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setUploading(true);
    
    const form = e.currentTarget;
    const formData = new FormData(form);
    
    try {
      // multipart: the browser sets the Content-Type with the boundary (apiClient.post would send JSON)
      const res = await apiClient.request(`/repo/upload`, { method: 'POST', body: formData, showErrorToast: false });

      if (!res.ok) throw new Error(res.error || 'Upload failed');
      
      setShowUploadModal(false);
      fetchFiles();
      fetchStats();
      form.reset();
    } catch (err) {
      alert('Upload failed: ' + (err instanceof Error ? err.message : 'Unknown error'));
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
        throw new Error('Cache failed');
      }
      
      setShowCacheModal(false);
      fetchFiles();
      fetchStats();
      form.reset();
    } catch (err) {
      alert('Cache failed: ' + (err instanceof Error ? err.message : 'Unknown error'));
    } finally {
      setUploading(false);
    }
  };

  const handleDelete = async (id: string, filename: string) => {
    if (!confirm(`Delete ${filename}?`)) return;
    
    try {
      const res = await apiClient.delete(`/repo/files/${id}`, { showErrorToast: false });
      if (res) {
        fetchFiles();
        fetchStats();
      }
    } catch (err) {
      alert('Delete failed');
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
          title="📦 Software Repository"
          description="Local package storage for your fleet"
          actions={canWrite ? (
            <div className="flex gap-3">
              <button
                onClick={() => setShowCacheModal(true)}
                className="px-4 py-2 bg-purple-600 text-white rounded-lg hover:bg-purple-700 flex items-center gap-2"
              >
                🔗 Cache URL
              </button>
              <button
                onClick={() => setShowUploadModal(true)}
                className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 flex items-center gap-2"
              >
                ⬆️ Upload
              </button>
            </div>
          ) : undefined}
        />

        {/* Stats Cards */}
        {stats && (
          <div className="grid grid-cols-4 gap-4">
            <div className="bg-card rounded-xl shadow p-6">
              <div className="text-3xl font-bold">{stats.totalFiles}</div>
              <div className="text-muted-foreground">Total Files</div>
            </div>
            <div className="bg-card rounded-xl shadow p-6">
              <div className="text-3xl font-bold">{stats.totalSizeFormatted}</div>
              <div className="text-muted-foreground">Total Size</div>
            </div>
            <div className="bg-card rounded-xl shadow p-6">
              <div className="text-3xl font-bold">{stats.totalDownloads}</div>
              <div className="text-muted-foreground">Downloads</div>
            </div>
            <div className="bg-card rounded-xl shadow p-6">
              <div className="flex gap-2 flex-wrap">
                {stats.byType.map(t => (
                  <span key={t.type} className="px-2 py-1 bg-muted rounded text-sm">
                    {getTypeIcon(t.type)} {t.count}
                  </span>
                ))}
              </div>
              <div className="text-muted-foreground mt-2">By Type</div>
            </div>
          </div>
        )}

        {/* Filters */}
        <div className="flex gap-4">
          <input
            type="text"
            placeholder="🔍 Search files..."
            value={searchQuery}
            onChange={e => setSearchQuery(e.target.value)}
            className="flex-1 border rounded-lg px-4 py-2"
          />
          <select
            value={typeFilter}
            onChange={e => setTypeFilter(e.target.value)}
            className="border rounded-lg px-4 py-2"
          >
            <option value="">All Types</option>
            <option value="msi">📦 MSI</option>
            <option value="exe">⚙️ EXE</option>
            <option value="ps1">📜 PowerShell</option>
            <option value="sql-cu">🗄️ SQL CU</option>
            <option value="zip">🗜️ ZIP</option>
            <option value="other">📄 Other</option>
          </select>
          <input
            type="text"
            placeholder="Category..."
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
                <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">File</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">Type</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">Version</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">Size</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">Downloads</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">Actions</th>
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
                  <td className="px-6 py-4 text-sm text-muted-foreground">{file.downloads}</td>
                  <td className="px-6 py-4">
                    <div className="flex gap-2">
                      <a
                        href={`${API_URL}${file.downloadUrl}`}
                        className="text-blue-400 hover:underline text-sm"
                        download
                      >
                        ⬇️ Download
                      </a>
                      <button
                        onClick={() => void copyText(`${API_URL}${file.downloadUrl}`)}
                        className="text-muted-foreground hover:text-foreground text-sm"
                      >
                        📋 Copy URL
                      </button>
                      {canWrite && (
                        <button
                          onClick={() => handleDelete(file.id, file.filename)}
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
                    No files in repository. Upload some packages to get started!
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
            <h2 className="text-xl font-semibold mb-4">⬆️ Upload File</h2>
            <form onSubmit={handleUpload} className="space-y-4">
              <div>
                <label className="block text-sm font-medium mb-1">File *</label>
                <input
                  type="file"
                  name="file"
                  required
                  className="w-full border rounded-lg px-3 py-2"
                />
              </div>
              <div>
                <label className="block text-sm font-medium mb-1">Display Name</label>
                <input
                  type="text"
                  name="display_name"
                  placeholder="Friendly name"
                  className="w-full border rounded-lg px-3 py-2"
                />
              </div>
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-sm font-medium mb-1">Version</label>
                  <input
                    type="text"
                    name="version"
                    placeholder="1.0.0"
                    className="w-full border rounded-lg px-3 py-2"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">Category</label>
                  <input
                    type="text"
                    name="category"
                    placeholder="sql-updates"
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
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={uploading}
                  className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:opacity-50"
                >
                  {uploading ? 'Uploading...' : 'Upload'}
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
            <h2 className="text-xl font-semibold mb-4">🔗 Cache Remote URL</h2>
            <form onSubmit={handleCache} className="space-y-4">
              <div>
                <label className="block text-sm font-medium mb-1">URL *</label>
                <input
                  type="url"
                  name="url"
                  required
                  placeholder="https://download.microsoft.com/..."
                  className="w-full border rounded-lg px-3 py-2"
                />
              </div>
              <div>
                <label className="block text-sm font-medium mb-1">Display Name</label>
                <input
                  type="text"
                  name="display_name"
                  placeholder="SQL Server 2022 CU15"
                  className="w-full border rounded-lg px-3 py-2"
                />
              </div>
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-sm font-medium mb-1">Version</label>
                  <input
                    type="text"
                    name="version"
                    placeholder="CU15"
                    className="w-full border rounded-lg px-3 py-2"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">Category</label>
                  <input
                    type="text"
                    name="category"
                    placeholder="sql-cu"
                    className="w-full border rounded-lg px-3 py-2"
                  />
                </div>
              </div>
              <p className="text-sm text-muted-foreground">
                This will download the file from the URL and store it locally.
              </p>
              <div className="flex justify-end gap-3 mt-6">
                <button
                  type="button"
                  onClick={() => setShowCacheModal(false)}
                  className="px-4 py-2 text-muted-foreground hover:bg-muted rounded-lg"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={uploading}
                  className="px-4 py-2 bg-purple-600 text-white rounded-lg hover:bg-purple-700 disabled:opacity-50"
                >
                  {uploading ? 'Caching...' : 'Cache File'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
