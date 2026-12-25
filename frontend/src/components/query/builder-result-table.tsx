"use client";

import Link from "next/link";
import { formatDateTimeMinutes, formatLocalDate, formatNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";

const TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/;
const DATE = /^\d{4}-\d{2}-\d{2}$/;
const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const HOST = "hostname";

/** The rows of a query: the host name stays in view while the table scrolls, and links to the node when the result has its ID */
export function BuilderResultTable({ result, onSort }: {
  result: { columns: string[]; rows: Record<string, unknown>[] };
  onSort: (column: string) => void;
}) {
  const { t } = useI18n();

  const text = (value: unknown): string => {
    if (value === null || value === undefined || value === "") return "-";
    if (typeof value === "boolean") return t(value ? "common.yes" : "common.no");
    // whole numbers as they are: they can be IDs, ports or event numbers
    if (typeof value === "number") return Number.isInteger(value) ? String(value) : formatNumber(value, { maximumFractionDigits: 2, useGrouping: false });
    if (typeof value === "object") return JSON.stringify(value);
    const s = String(value);
    return TIME.test(s) ? formatDateTimeMinutes(s, s) : DATE.test(s) ? formatLocalDate(s, undefined, s) : s;
  };

  return (
    <div className="max-h-[500px] overflow-auto" data-testid="query-result">
      <table className="w-full text-sm">
        <thead>
          <tr>
            <th className="sticky top-0 z-10 w-10 bg-muted px-3 py-2 text-left text-xs font-medium text-muted-foreground">#</th>
            {result.columns.map((col) => (
              <th
                key={col}
                className={`sticky top-0 cursor-pointer whitespace-nowrap bg-muted px-3 py-2 text-left text-xs font-medium text-muted-foreground hover:text-primary ${col === HOST ? "left-0 z-20" : "z-10"}`}
                onClick={() => onSort(col)}
              >
                {col}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-border/50">
          {result.rows.map((row, i) => {
            const nodeId = typeof row.node_id === "string" && UUID.test(row.node_id) ? row.node_id : null;
            return (
              <tr key={i} className="group">
                <td className="px-3 py-1.5 text-xs text-muted-foreground/70 group-hover:bg-muted/30">{i + 1}</td>
                {result.columns.map((col) => {
                  const shown = text(row[col]);
                  return (
                    <td
                      key={col}
                      className={`max-w-xs truncate whitespace-nowrap px-3 py-1.5 font-mono text-xs ${shown === "-" ? "text-muted-foreground" : "text-foreground"} ${col === HOST ? "sticky left-0 bg-background group-hover:bg-muted" : "group-hover:bg-muted/30"}`}
                      title={shown}
                    >
                      {col === HOST && nodeId && shown !== "-"
                        ? <Link href={`/nodes/${nodeId}`} className="text-primary hover:underline">{shown}</Link>
                        : shown}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
