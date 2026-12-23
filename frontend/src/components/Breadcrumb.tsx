"use client";

import { usePathname } from "next/navigation";
import Link from "next/link";
import { motion } from "framer-motion";
import { ChevronRight, Home } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { useRecentlyOpened } from "@/hooks/useRecentlyOpened";
import { crumbLabel } from "@/lib/routes";

/** The bar's width from which a crumb before the last shows, by its distance to the last one: the direct parent first,
 *  the farthest last. Without that room the crumb goes with its arrow - never an arrow with nothing behind it. */
const SHOWN_FROM = ["@min-[11rem]:flex", "@min-[17rem]:flex", "@min-[23rem]:flex", "@min-[29rem]:flex"];

export function BreadcrumbTrail() {
  const pathname = usePathname();
  const { t } = useI18n();
  const { recent } = useRecentlyOpened();

  if (!pathname || pathname === "/" || pathname === "/login") return null;

  const segments = pathname.split("/").filter(Boolean);

  // names reported by detail pages (a group's name instead of its id)
  const names = new Map(recent.filter((r) => r.name).map((r) => [r.href, r.name as string]));
  const crumbs = segments.map((_, i) => {
    const href = "/" + segments.slice(0, i + 1).join("/");
    return { label: crumbLabel(href, t, names.get(href)), href };
  });

  // One line at every width (a long hostname at 360 px included): nothing wraps; a crumb that does not fit is cut with
  // an ellipsis, its full name on hover (title). Chevrons and the home icon never shrink. The crumbs before the last
  // keep their width; the last one (the object's name, the long one) gets the room that is left (flex-basis 0), at
  // least 3 rem - so "Nodes" stays whole; a parent without room is hidden with its arrow (docs/UI-STYLE.md).
  return (
    <div className="@container">
    <motion.nav
      initial={{ opacity: 0, x: -12 }}
      animate={{ opacity: 1, x: 0 }}
      transition={{ duration: 0.2 }}
      className="flex min-w-0 items-center gap-1.5 overflow-hidden whitespace-nowrap px-6 py-2 text-xs text-muted-foreground bg-background border-b border-border/50"
      data-testid="breadcrumb"
    >
      <Link href="/" className="shrink-0 hover:text-foreground transition-colors">
        <Home className="h-3.5 w-3.5" />
      </Link>
      {crumbs.map((crumb, i) => (
        <span key={crumb.href} className={`items-center gap-1.5 ${i === crumbs.length - 1 ? "flex min-w-12 flex-1"
          : `hidden min-w-0 ${SHOWN_FROM[Math.min(crumbs.length - 2 - i, SHOWN_FROM.length - 1)]}`}`}>
          <ChevronRight className="h-3 w-3 shrink-0 text-zinc-700" />
          {i === crumbs.length - 1 ? (
            <span className="truncate text-foreground font-medium" title={crumb.label} data-testid="breadcrumb-current">{crumb.label}</span>
          ) : (
            <Link href={crumb.href} className="truncate hover:text-foreground transition-colors" title={crumb.label}>
              {crumb.label}
            </Link>
          )}
        </span>
      ))}
    </motion.nav>
    </div>
  );
}
