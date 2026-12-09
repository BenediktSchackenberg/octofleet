"use client";
import { apiClient } from "@/lib/api-client";
import { getAuthHeader, useAuth } from "@/lib/auth-context";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { API_URL } from '@/lib/api-config';
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { SearchInput } from "@/components/ui/search-input";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { PackageCategoryIcon } from "@/components/package-category-icon";
import { Package as PackageIcon, Plus } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { formatNumber } from "@/lib/format";
import { PACKAGE_CATEGORIES, categoryLabel } from "@/lib/package-categories";



interface Package {
  id: string;
  name: string;
  displayName: string;
  vendor: string | null;
  description: string | null;
  category: string | null;
  osType: string;
  iconUrl: string | null;
  tags: string[];
  isActive: boolean;
  latestVersion: string | null;
  versionCount: number;
}

interface Category {
  name: string;
  count: number;
}

function CreatePackageDialog({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const { t } = useI18n();
  const [name, setName] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [vendor, setVendor] = useState("");
  const [description, setDescription] = useState("");
  const [category, setCategory] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError("");

    // Generate name from displayName if not set
    const pkgName = name || displayName.toLowerCase().replace(/[^a-z0-9]+/g, "-");

    try {
      const data = await apiClient.post<{ detail?: string }>(`/packages`, {
          name: pkgName,
          displayName: displayName || name,
          vendor: vendor || null,
          description: description || null,
          category: category || null,
        }, { showErrorToast: false });

      if (!data) {
        throw new Error(t("packagesPage.createFailed"));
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
    <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>{t("packagesPage.createTitle")}</DialogTitle>
        </DialogHeader>

        {error && <p role="alert" className="text-sm text-red-600 dark:text-red-500">{error}</p>}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="grid grid-cols-2 gap-4">
            <FormField label={t("packagesPage.displayName")} htmlFor="pkg-display-name" required>
              <Input id="pkg-display-name" type="text" value={displayName} onChange={(e) => setDisplayName(e.target.value)}
                placeholder={t("packagesPage.displayNamePlaceholder")} required />
            </FormField>
            <FormField label={t("packagesPage.technicalName")} htmlFor="pkg-name">
              <Input id="pkg-name" type="text" value={name} onChange={(e) => setName(e.target.value)}
                placeholder={t("packagesPage.technicalNamePlaceholder")} className="font-mono" />
            </FormField>
          </div>

          <div className="grid grid-cols-2 gap-4">
            <FormField label={t("packagesPage.vendor")} htmlFor="pkg-vendor">
              <Input id="pkg-vendor" type="text" value={vendor} onChange={(e) => setVendor(e.target.value)}
                placeholder={t("packagesPage.vendorPlaceholder")} />
            </FormField>
            <FormField label={t("packagesPage.category")} htmlFor="pkg-category">
              <select id="pkg-category" value={category} onChange={(e) => setCategory(e.target.value)} className={`${SELECT_FIELD} w-full`}>
                <option value="">{t("packagesPage.selectCategory")}</option>
                {PACKAGE_CATEGORIES.map((c) => (
                  <option key={c} value={c}>{t(`packagesPage.categoryNames.${c}`)}</option>
                ))}
              </select>
            </FormField>
          </div>

          <FormField label={t("common.description")} htmlFor="pkg-description">
            <Textarea id="pkg-description" value={description} onChange={(e) => setDescription(e.target.value)}
              placeholder={t("packagesPage.descriptionPlaceholder")} rows={3} />
          </FormField>

          <DialogFooter className="gap-2 pt-2">
            <Button type="button" variant="outline" onClick={onClose}>{t("common.cancel")}</Button>
            <Button type="submit" disabled={loading || !displayName}>
              {loading ? t("packagesPage.creating") : t("packagesPage.create")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export default function PackagesPage() {
  const { hasPermission } = useAuth();
  const { t } = useI18n();
  const router = useRouter();
  const canWrite = hasPermission("packages:write");
  const [packages, setPackages] = useState<Package[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [selectedCategory, setSelectedCategory] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);

  const fetchPackages = async () => {
    try {
      let url = `${API_URL}/api/v1/packages?`;
      if (selectedCategory) url += `category=${selectedCategory}&`;
      if (search) url += `search=${encodeURIComponent(search)}`;

      const resp = await fetch(url, {
        headers: { ...getAuthHeader() },
      });
      const data = await resp.json();
      setPackages(data.packages || []);
    } catch (err) {
      console.error("Failed to fetch packages:", err);
    } finally {
      setLoading(false);
    }
  };

  const fetchCategories = async () => {
    try {
      const data = await apiClient.get<{ categories: Category[] }>(`/package-categories`, { showErrorToast: false });
      setCategories(data?.categories || []);
    } catch (err) {
      console.error("Failed to fetch categories:", err);
    }
  };

  useEffect(() => {
    fetchPackages();
    fetchCategories();
  }, [selectedCategory, search]);

  const filtered = !!(search || selectedCategory);

  return (
    <div className="p-6">
      <div className="max-w-7xl">
        <PageHeader
          title={t("packages.title")}
          description={t("packagesPage.description")}
          icon={PackageIcon}
          actions={canWrite ? (
            <Button size="sm" onClick={() => setShowCreate(true)}>
              <Plus aria-hidden="true" />{t("packagesPage.newPackage")}
            </Button>
          ) : undefined}
        />

        {/* One filter row: the search and the category (the categories were a box beside the list) */}
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <SearchInput value={search} onChange={setSearch} label={t("packagesPage.searchPlaceholder")} className="w-72" testId="packages-search" />
          <select value={selectedCategory ?? ""} onChange={(e) => setSelectedCategory(e.target.value || null)}
            aria-label={t("packagesPage.categories")} className={`${SELECT_FIELD} w-56`} data-testid="packages-category">
            <option value="">{t("packagesPage.allCount", { count: formatNumber(packages.length) })}</option>
            {categories.map((cat) => (
              <option key={cat.name} value={cat.name}>{`${categoryLabel(t, cat.name)} (${formatNumber(cat.count)})`}</option>
            ))}
          </select>
        </div>

        {loading ? (
          <p className="py-6 text-sm text-muted-foreground">{t("common.loading")}</p>
        ) : packages.length === 0 ? (
          // Empty is one line
          <p className="border-t py-3 text-sm text-muted-foreground" data-testid="packages-empty">
            {filtered ? t("packagesPage.noMatches") : t("packagesPage.noPackagesYet")}{" "}
            {!filtered && canWrite && (
              <button type="button" className="underline hover:text-foreground" onClick={() => setShowCreate(true)}>{t("packagesPage.createFirst")}</button>
            )}
          </p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("packagesPage.columns.package")}</TableHead>
                <TableHead>{t("packagesPage.vendor")}</TableHead>
                <TableHead>{t("packagesPage.category")}</TableHead>
                <TableHead>{t("packagesPage.columns.latestVersion")}</TableHead>
                <TableHead className="text-right">{t("packagesPage.columns.versions")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {packages.map((pkg) => (
                <TableRow key={pkg.id} className="cursor-pointer" onClick={() => router.push(`/packages/${pkg.id}`)}>
                  <TableCell className="max-w-[420px]">
                    <div className="flex items-center gap-2">
                      {pkg.iconUrl ? <img src={pkg.iconUrl} alt="" className="size-4 shrink-0" /> : <PackageCategoryIcon category={pkg.category} />}
                      <Link href={`/packages/${pkg.id}`} className="truncate font-medium hover:underline" title={pkg.displayName}
                        onClick={(e) => e.stopPropagation()}>{pkg.displayName}</Link>
                    </div>
                    {pkg.description && <div className="truncate pl-6 text-xs text-muted-foreground" title={pkg.description}>{pkg.description}</div>}
                  </TableCell>
                  <TableCell>{pkg.vendor || <span className="text-muted-foreground">-</span>}</TableCell>
                  <TableCell>{pkg.category ? categoryLabel(t, pkg.category) : <span className="text-muted-foreground">-</span>}</TableCell>
                  <TableCell className="font-mono">{pkg.latestVersion || <span className="font-sans text-muted-foreground">-</span>}</TableCell>
                  <TableCell className="text-right tabular-nums">{formatNumber(pkg.versionCount)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </div>

      {showCreate && (
        <CreatePackageDialog
          onClose={() => setShowCreate(false)}
          onCreated={() => {
            fetchPackages();
            fetchCategories();
          }}
        />
      )}
    </div>
  );
}
