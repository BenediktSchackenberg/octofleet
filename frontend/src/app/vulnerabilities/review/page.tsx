"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ArrowLeft, ListChecks } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { PageHeader } from "@/components/ui/PageHeader";
import { Section } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

interface ReviewItem {
  name: string;
  publisher: string;
  os_family: string;
  nodes: number;
  versions: string[];
  reason: string;
  first_seen: string;
  new: boolean;
}

interface ReviewList {
  previous_visit: string | null;
  items: ReviewItem[];
  no_source: { reason: string; count: number; items: ReviewItem[] };
}

/** The scan's reasons in the reader's language where they are known; others as the server wrote them. */
const KNOWN_REASONS: Record<string, string> = {
  "No unambiguous application CPE": "noCpe",
  "Never checked": "never",
  "Installed version cannot be represented safely as a CPE version": "unsafeVersion",
  "Rolling distribution without advisories: only key packages are checked (NVD, by upstream version)": "rolling",
  "Linux distribution release is not supported for OSV matching": "unsupportedRelease",
  "Kernel package that is not the running kernel": "oldKernel",
};

/** Programs no vulnerability source can check (Secure > Vulnerabilities > Review): what to map, what to accept. */
export default function VulnerabilityReviewPage() {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const allowed = hasPermission("settings:write");
  const r = (key: string, vars?: Record<string, string | number>) => t(`vulnReview.${key}`, vars);
  const [data, setData] = useState<ReviewList | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!allowed) return;
    apiClient.get<ReviewList>("/vulnerabilities/review", { showErrorToast: false })
      .then((result) => (result ? setData(result) : setFailed(true)));
  }, [allowed]);

  if (!allowed) return <p className="p-6 text-sm text-muted-foreground">{r("noPermission")}</p>;
  const reason = (text: string) => (KNOWN_REASONS[text] ? r(`reasons.${KNOWN_REASONS[text]}`) : text);
  const newCount = data?.items.filter((i) => i.new).length ?? 0;
  const mapping = (item: ReviewItem) => `/settings/vulnerability-mappings?q=${encodeURIComponent(item.name)}`;

  return (
    <div className="space-y-8 p-6">
      <PageHeader title={r("title")} description={r("description")}
        actions={<Link href="/vulnerabilities" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
          <ArrowLeft className="size-4" aria-hidden="true" />{r("back")}</Link>} />
      {failed && <p className="text-sm text-muted-foreground">{r("loadError")}</p>}
      {data && (
        <>
          <p className="text-sm text-muted-foreground" data-testid="review-summary">
            {r("summary", { count: data.items.length, new: newCount })}
            {data.previous_visit && <> · {r("previousVisit", { time: formatDateTime(data.previous_visit) })}</>}
          </p>
          <Section title={r("unknownTitle")} icon={ListChecks}>
            {data.items.length === 0 ? <p className="text-sm text-muted-foreground">{r("none")}</p> : (
              <Table data-testid="review-table">
                <TableHeader>
                  <TableRow>
                    <TableHead>{r("colProgram")}</TableHead>
                    <TableHead>{r("colPublisher")}</TableHead>
                    <TableHead>{r("colVersions")}</TableHead>
                    <TableHead className="text-right">{r("colNodes")}</TableHead>
                    <TableHead>{r("colReason")}</TableHead>
                    <TableHead>{r("colFirstSeen")}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.items.map((item) => (
                    <TableRow key={`${item.name}\0${item.publisher}`} data-testid="review-row">
                      <TableCell className="font-medium">
                        <Link href={mapping(item)} className="hover:underline" title={r("mapHint")}>{item.name}</Link>
                        {item.new && <span data-testid="review-new" className="ml-2 rounded bg-blue-600 px-1.5 py-0.5 text-xs font-semibold text-white">{r("new")}</span>}
                      </TableCell>
                      <TableCell className="text-muted-foreground">{item.publisher || "-"}</TableCell>
                      <TableCell className="max-w-56 truncate font-mono text-xs" title={item.versions.join(", ")}>{item.versions.join(", ")}</TableCell>
                      <TableCell className="text-right">{item.nodes}</TableCell>
                      <TableCell className="text-muted-foreground">{reason(item.reason)}</TableCell>
                      <TableCell className="whitespace-nowrap text-muted-foreground">{formatDateTime(item.first_seen)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </Section>
          {data.no_source.count > 0 && (
            <Section title={r("noSourceTitle", { count: data.no_source.count })} icon={ListChecks}>
              <p className="mb-2 text-sm text-muted-foreground" data-testid="review-no-source">{r("noSourceText")}</p>
              <p className="text-sm">{data.no_source.items.map((i) => `${i.name} (${i.nodes})`).join(" · ")}</p>
            </Section>
          )}
        </>
      )}
    </div>
  );
}
