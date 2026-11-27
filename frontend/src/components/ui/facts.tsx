"use client";

import type { LucideIcon } from "lucide-react";

/** The node page's building blocks: a section (a line above its title, an optional link on the right),
 *  groups of facts by topic (a small title over label-value rows, read top to bottom) and states as
 *  coloured text. Groups sit side by side on wide screens, one under another otherwise. */

/** A section of a tab: a line above its title - stronger than the rows' hairlines - marks where a topic
 *  starts; an optional link on the right */
export function Section({ id, title, icon: Icon, action, children }: {
  id?: string; title: string; icon?: LucideIcon; action?: React.ReactNode; children: React.ReactNode;
}) {
  return (
    <section id={id} className="scroll-mt-4 border-t border-foreground/25 pt-5 first:border-t-0 first:pt-1">
      <div className="mb-3 flex items-center justify-between gap-4">
        <h2 className="flex items-center gap-2 text-base font-semibold">
          {Icon && <Icon className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />}{title}
        </h2>
        {action}
      </div>
      {children}
    </section>
  );
}

type Row = [label: string, value: React.ReactNode];
const hasValue = ([, value]: Row) => value !== null && value !== undefined && value !== "" && value !== false;

/** Facts as label-value rows (one column; `columns={2}` from xl on); the value follows its label (a fixed
 *  label column), rows without a value are left out */
export function Facts({ items, columns = 1 }: { items: Row[]; columns?: 1 | 2 }) {
  const rows = items.filter(hasValue);
  if (rows.length === 0) return null;
  return (
    <dl className={`grid border-t ${columns === 2 ? "xl:grid-cols-2 xl:gap-x-10" : ""}`}>
      {rows.map(([label, value], i) => (
        <div key={`${label}-${i}`} className="grid grid-cols-[9.5rem_minmax(0,1fr)] items-baseline gap-x-3 border-b py-1.5 text-sm">
          <dt className="truncate text-muted-foreground" title={label}>{label}</dt>
          <dd className="min-w-0 truncate" title={typeof value === "string" ? value : undefined}>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** A group of facts on one topic (processor, one network adapter, Defender, ...): a small title over its
 *  rows; left out when it has no values */
export function FactGroup({ title, items }: { title: string; items: Row[] }) {
  if (!items.some(hasValue)) return null;
  return (
    <div className="min-w-0">
      <h3 className="mb-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">{title}</h3>
      <Facts items={items} />
    </div>
  );
}

/** Groups side by side on wide screens, one under another otherwise - with clear space between them */
export function FactGroups({ children }: { children: React.ReactNode }) {
  return <div className="grid gap-x-10 gap-y-7 xl:grid-cols-2">{children}</div>;
}

/** A state as coloured text in a facts row: good green, bad red, warn amber, else plain */
export function StateText({ tone, children }: { tone?: "good" | "bad" | "warn"; children: React.ReactNode }) {
  const color = tone === "good" ? "text-green-500" : tone === "bad" ? "text-red-500" : tone === "warn" ? "text-amber-500" : "";
  return <span className={color}>{children}</span>;
}
