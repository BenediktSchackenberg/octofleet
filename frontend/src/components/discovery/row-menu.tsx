"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { MoreHorizontal } from "lucide-react";
import { DropdownMenu } from "radix-ui";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n-context";

/** One entry of a row's "..." menu: an action or a link (by UUID, built by the caller) */
export type RowMenuItem = { label: string; onSelect?: () => void; href?: string; testId?: string; danger?: boolean };

/** The primary button of a row: the fixed width of its slot, one line (a long translation is cut, its full text on hover) */
export const PRIMARY = "w-full truncate px-2 text-xs";

const ITEM = "flex w-full cursor-pointer select-none items-center rounded-sm px-2 py-1.5 text-sm outline-none "
  + "data-[highlighted]:bg-muted data-[disabled]:pointer-events-none data-[disabled]:opacity-50";

/**
 * The actions of a row on Fleet -> Discovered, the same layout on every row: one primary button in a slot of fixed
 * width (empty when the row has none), then "..." with the rest. The menu is Radix's: arrow keys, Enter or Space,
 * Escape closes it and returns the focus to "...". The caller passes only what the user may do (permissions).
 */
export function RowActions({ name, primary, items }: { name: string; primary: ReactNode | null; items: RowMenuItem[] }) {
  const { t } = useI18n();
  return (
    <div className="flex items-center justify-end gap-1">
      <div className="w-[8rem] shrink-0" data-testid="discovered-primary">{primary}</div>
      {items.length === 0 ? <span className="size-8 shrink-0" aria-hidden /> : (
        <DropdownMenu.Root modal={false}>
          <DropdownMenu.Trigger asChild>
            <Button size="icon-sm" variant="outline" className="shrink-0" aria-label={t("discovered.moreActions", { name })}
              data-testid="discovered-more"><MoreHorizontal className="h-4 w-4" /></Button>
          </DropdownMenu.Trigger>
          <DropdownMenu.Portal>
            <DropdownMenu.Content align="end" sideOffset={4} data-testid="discovered-menu"
              className="z-50 min-w-[12rem] rounded-md border bg-popover p-1 text-popover-foreground shadow-md">
              {items.map((item) => item.href
                ? <DropdownMenu.Item key={item.label} asChild className={ITEM}>
                    <Link href={item.href} data-testid={item.testId}>{item.label}</Link></DropdownMenu.Item>
                : <DropdownMenu.Item key={item.label} onSelect={item.onSelect} data-testid={item.testId}
                    className={`${ITEM} ${item.danger ? "text-red-600 dark:text-red-500" : ""}`}>{item.label}</DropdownMenu.Item>)}
            </DropdownMenu.Content>
          </DropdownMenu.Portal>
        </DropdownMenu.Root>)}
    </div>
  );
}
