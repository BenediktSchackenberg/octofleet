"use client";

import { useI18n } from "@/lib/i18n-context";
import { toast } from "sonner";

import { useState } from "react";
import { Download, FileJson, FileSpreadsheet, Table2 } from "lucide-react";
import { getAuthHeader } from "@/lib/auth-context";
import { API_URL } from '@/lib/api-config';



type ExportType = "nodes" | "software" | "compliance" | "vulnerabilities" | "jobs";

interface ExportButtonsProps {
  type: ExportType;
  className?: string;
  showExcel?: boolean;
}

export type ExportFormat = "json" | "csv" | "excel";

function exportUrl(type: ExportType, format: ExportFormat): string {
  return format === "excel"
    ? `${API_URL}/api/v1/export/${type}/excel`
    : `${API_URL}/api/v1/export/${type}?format=${format}`;
}

function defaultFileName(type: ExportType, format: ExportFormat): string {
  const day = new Date().toISOString().split("T")[0];
  return `${type}_${day}.${format === "excel" ? "xlsx" : format}`;
}

/**
 * Downloads an export with the session's Authorization header and saves it as a file. A new tab
 * (window.open, <a target>) sends no header - the session token is not a cookie - and must not
 * carry the token in its URL. Returns false when the server refused or failed.
 */
export async function downloadExport(type: ExportType, format: ExportFormat): Promise<boolean> {
  const res = await fetch(exportUrl(type, format), { headers: getAuthHeader() });
  if (!res.ok) return false;
  const blob = format === "json"
    ? new Blob([JSON.stringify(await res.json(), null, 2)], { type: "application/json" })
    : await res.blob();
  const disposition = res.headers.get("Content-Disposition") || "";
  const name = /filename="?([^";]+)"?/.exec(disposition)?.[1] || defaultFileName(type, format);
  const downloadUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = downloadUrl;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(downloadUrl);
  return true;
}

export function ExportButtons({ type, className = "", showExcel = true }: ExportButtonsProps) {
  const { t } = useI18n();
  const [exporting, setExporting] = useState(false);

  async function handleExport(format: ExportFormat) {
    setExporting(true);
    try {
      if (!(await downloadExport(type, format))) toast.error(t("widgets.export.failed"));
    } catch (e) {
      console.error("Export failed:", e);
      toast.error(t("widgets.export.failed"));
    } finally {
      setExporting(false);
    }
  }

  return (
    <div className={`flex gap-2 ${className}`}>
      {showExcel && (
        <button
          onClick={() => handleExport("excel")}
          disabled={exporting}
          className="flex items-center gap-1 px-3 py-1.5 bg-green-600 hover:bg-green-700 text-white rounded text-sm disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted"
          title={t("widgets.export.asFormat", { format: "Excel" })}
        >
          <Table2 className="h-4 w-4" />
          Excel{/* i18n-ignore */}
        </button>
      )}
      <button
        onClick={() => handleExport("csv")}
        disabled={exporting}
        className="flex items-center gap-1 px-3 py-1.5 bg-secondary hover:bg-secondary/80 rounded text-sm disabled:opacity-50"
        title={t("widgets.export.asFormat", { format: "CSV" })}
      >
        <FileSpreadsheet className="h-4 w-4" />
        CSV{/* i18n-ignore */}
      </button>
      <button
        onClick={() => handleExport("json")}
        disabled={exporting}
        className="flex items-center gap-1 px-3 py-1.5 bg-secondary hover:bg-secondary/80 rounded text-sm disabled:opacity-50"
        title={t("widgets.export.asFormat", { format: "JSON" })}
      >
        <FileJson className="h-4 w-4" />
        JSON{/* i18n-ignore */}
      </button>
    </div>
  );
}

const FORMAT_LABELS: Record<ExportFormat, string> = { excel: "Excel", csv: "CSV", json: "JSON" };

// Quick export dropdown for nav/header
export function ExportDropdown() {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [exporting, setExporting] = useState<string | null>(null);

  const exports: { type: ExportType; label: string; icon: string; hasExcel: boolean }[] = [
    { type: "nodes", label: t("nav.nodes"), icon: "🖥️", hasExcel: true },
    { type: "software", label: t("nodes.software"), icon: "📦", hasExcel: true },
    { type: "vulnerabilities", label: t("nav.vulnerabilities"), icon: "🔓", hasExcel: true },
    { type: "jobs", label: t("widgets.export.jobs30d"), icon: "📋", hasExcel: true },
    { type: "compliance", label: t("nav.compliance"), icon: "🛡️", hasExcel: false },
  ];

  async function download(type: ExportType, format: ExportFormat) {
    setExporting(`${type}:${format}`);
    try {
      if (!(await downloadExport(type, format))) toast.error(t("widgets.export.failed"));
    } catch (e) {
      console.error("Export failed:", e);
      toast.error(t("widgets.export.failed"));
    } finally {
      setExporting(null);
    }
  }

  return (
    <div className="relative">
      <button
        onClick={() => setOpen(!open)}
        className="flex items-center gap-2 px-3 py-2 bg-secondary hover:bg-secondary/80 rounded text-sm"
      >
        <Download className="h-4 w-4" />
        {t("widgets.export.button")}
      </button>
      
      {open && (
        <>
          <div 
            className="fixed inset-0 z-40" 
            onClick={() => setOpen(false)}
          />
          <div className="absolute right-0 top-full mt-1 z-50 bg-popover border border-border rounded-md shadow-lg min-w-56">
            <div className="p-2">
              <p className="text-xs text-muted-foreground px-2 py-1">{t("widgets.export.title")}</p>
              {exports.map((exp) => (
                <div key={exp.type} className="py-1">
                  <div className="px-2 py-1 text-sm font-medium flex items-center gap-2">
                    {exp.icon} {exp.label}
                  </div>
                  <div className="flex gap-1 px-2">
                    {(["excel", "csv", "json"] as const)
                      .filter((format) => format !== "excel" || exp.hasExcel)
                      .map((format) => (
                        <button
                          key={format}
                          onClick={() => download(exp.type, format)}
                          disabled={exporting === `${exp.type}:${format}`} aria-busy={exporting === `${exp.type}:${format}` || undefined}
                          data-testid={`export-${exp.type}-${format}`}
                          className={`flex-1 text-center px-2 py-1 text-xs rounded disabled:opacity-50 ${
                            format === "excel" ? "bg-green-600 hover:bg-green-700 text-white" : "bg-secondary hover:bg-secondary/80"
                          }`}
                        >
                          {exporting === `${exp.type}:${format}` ? "..." : FORMAT_LABELS[format] /* i18n-ignore */}
                        </button>
                      ))}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
