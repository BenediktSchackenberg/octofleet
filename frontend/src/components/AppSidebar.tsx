"use client";

import Link from "next/link";
import Image from "next/image";
import { usePathname } from "next/navigation";
import { useState, useEffect } from "react";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { useNavBadges } from "@/hooks/useNavBadges";
import { useClusterSetting } from "@/lib/cluster-setting";
import { ChevronLeft, ChevronRight, X } from "lucide-react";
import { NAV_GROUPS, closestPage, isUnder, pageTrail, visiblePages } from "@/lib/navigation";

const STORAGE_KEY = "octofleet-sidebar-collapsed";

export function AppSidebar({ mobileOpen, onMobileClose }: { mobileOpen?: boolean; onMobileClose?: () => void }) {
  const pathname = usePathname();
  const { hasPermission } = useAuth();
  const { t } = useI18n();
  const badges = useNavBadges();
  // Settings -> Failover clusters: Auto shows Fleet -> Clusters once a node has reported a cluster, On always, Off never
  const { setting: clusterSetting } = useClusterSetting();
  const [collapsed, setCollapsed] = useState(false);

  useEffect(() => {
    const stored = localStorage.getItem(STORAGE_KEY);
    if (stored === "true") setCollapsed(true);
  }, []);

  const toggleCollapse = () => {
    const next = !collapsed;
    setCollapsed(next);
    localStorage.setItem(STORAGE_KEY, String(next));
  };

  const pages = visiblePages({ hasPermission, clustersShown: !!clusterSetting?.shown });
  const groups = NAV_GROUPS.map((group) => ({ ...group, items: pages.filter((page) => page.group === group.id) }))
    .filter((group) => group.items.length > 0);
  // the entry of the open page by its place: Users marks Settings, a node marks Nodes
  const open = closestPage(pathname ?? "");
  const activeSubHref = open ? pageTrail(open)[0].path : null;
  const activeGroup = groups.find((group) => group.items.some((item) => item.path === activeSubHref));

  // Badge counts per group and per sub-item
  // (each with a tooltip saying what it counts)
  type NavBadge = { count: number; variant: "critical" | "warning"; title: string };
  const groupBadges: Record<string, NavBadge> = {};
  const findingsTitle = t("nav.badges.findings", { count: badges.findings });
  if (badges.findings > 0) groupBadges["Secure"] = { count: badges.findings, variant: "critical", title: findingsTitle };
  const itemBadges: Record<string, NavBadge> = {};
  if (badges.failedJobs > 0) itemBadges["/jobs"] = { count: badges.failedJobs, variant: "warning", title: t("nav.badges.failedJobs", { count: badges.failedJobs }) };
  if (badges.alerts > 0) itemBadges["/settings"] = { count: badges.alerts, variant: "warning", title: t("nav.badges.alertsNotSent", { count: badges.alerts }) };
  if (badges.findings > 0) itemBadges["/security/findings"] = { count: badges.findings, variant: "critical", title: findingsTitle };

  const BadgePill = ({ count, variant, title }: NavBadge) => (
    <span
      title={title}
      className={`text-[10px] font-bold px-1.5 py-0.5 rounded-full ml-auto ${
        variant === "critical" ? "bg-red-500/20 text-red-400" : "bg-amber-500/20 text-amber-400"
      }`}
    >
      {count > 99 ? "99+" : count}
    </span>
  );

  // For mobile: overlay + drawer
  const isMobile = typeof window !== "undefined" && window.innerWidth < 768;

  const sidebarContent = (
    <div className="flex flex-col h-full w-full bg-sidebar border-r border-border">
      {/* Header with logo and collapse toggle */}
      <div className="flex items-center h-10 px-3 border-b border-border shrink-0">
        {!collapsed && (
          <Link href="/" className="flex items-center hover:opacity-80 transition-opacity" aria-label="Octofleet">{/* i18n-ignore: product name */}
            <Image src="/octofleet-logo-light.svg" alt="Octofleet" width={110} height={30} unoptimized className="dark:hidden" />{/* i18n-ignore: product name */}
            <Image src="/octofleet-logo-dark.svg" alt="" width={110} height={30} unoptimized className="hidden dark:block" />
          </Link>
        )}
        <div className="flex-1" />
        {mobileOpen ? (
          <button onClick={onMobileClose} className="p-1 text-muted-foreground hover:text-foreground">
            <X className="h-4 w-4" />
          </button>
        ) : (
          <button
            onClick={toggleCollapse}
            className="p-1 text-muted-foreground hover:text-foreground transition-colors"
            title={collapsed ? t("sidebar.expand") : t("sidebar.collapse")}
          >
            {collapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
          </button>
        )}
      </div>

      {/* Primary navigation */}
      <nav className="flex-1 overflow-y-auto py-2 px-2">
        {/* Standalone items */}
        {pages.filter((page) => page.group === "top").map(({ path: href, labelKey, icon }) => {
          const Icon = icon!;
          const active = isUnder(pathname, href);
          return (
            <Link
              key={href}
              href={href}
              onClick={onMobileClose}
              aria-current={active ? "page" : undefined}
              title={collapsed ? t(labelKey) : undefined}
              className={`flex items-center gap-3 h-11 rounded-lg mb-0.5 transition-colors ${
                collapsed ? "justify-center px-0" : "px-3"
              } ${
                active
                  ? "bg-cyan-500/10 text-cyan-400"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground"
              }`}
            >
              <Icon className="h-5 w-5 shrink-0" />
              {!collapsed && <span className="text-sm font-medium truncate">{t(labelKey)}</span>}
            </Link>
          );
        })}

        {/* Divider */}
        <div className="border-t border-border my-2" />

        {/* Group items */}
        {groups.map((group) => {
          const active = group === activeGroup;
          const Icon = group.icon;
          // Primary item links to first sub-item
          const primaryHref = group.items[0].path;

          return (
            <Link
              key={group.id}
              href={primaryHref}
              onClick={onMobileClose}
              data-active={active ? "true" : undefined}
              data-nav-group={group.id}
              title={collapsed ? t(group.labelKey) : undefined}
              className={`flex items-center gap-3 h-11 rounded-lg mb-0.5 transition-colors ${
                collapsed ? "justify-center px-0" : "px-3"
              } ${
                active
                  ? "bg-cyan-500/10 text-cyan-400"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground"
              }`}
            >
              <Icon className="h-5 w-5 shrink-0" />
              {!collapsed && <span className="text-sm font-medium truncate">{t(group.labelKey)}</span>}
              {!collapsed && groupBadges[group.id] && (
                <BadgePill {...groupBadges[group.id]} />
              )}
            </Link>
          );
        })}

        {/* Sub-items for active section */}
        {activeGroup && (
          <>
            <div className="border-t border-border my-2" />
            {!collapsed && (
              <div className="px-3 py-1 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                {t(activeGroup.labelKey)}
              </div>
            )}
            {activeGroup.items.map((item) => {
              // the most specific entry only: /patches/explorer is not also /patches
              const itemActive = item.path === activeSubHref;
              const ItemIcon = item.icon!;
              return (
                <Link
                  key={item.path}
                  href={item.path}
                  onClick={onMobileClose}
                  aria-current={itemActive ? "page" : undefined}
                  title={collapsed ? t(item.labelKey) : undefined}
                  className={`flex items-center gap-3 h-9 rounded-lg mb-0.5 transition-colors ${
                    collapsed ? "justify-center px-0" : "px-3 pl-5"
                  } ${
                    itemActive
                      ? "bg-cyan-500/10 text-cyan-400"
                      : "text-muted-foreground hover:bg-muted hover:text-foreground"
                  }`}
                >
                  <ItemIcon className="h-4 w-4 shrink-0" />
                  {!collapsed && <span className="text-sm truncate">{t(item.labelKey)}</span>}
                  {!collapsed && itemBadges[item.path] && (
                    <BadgePill {...itemBadges[item.path]} />
                  )}
                </Link>
              );
            })}
          </>
        )}
      </nav>
    </div>
  );

  // Mobile: slide-out drawer
  if (mobileOpen) {
    return (
      <>
        <div className="fixed inset-0 bg-black/50 z-40 md:hidden" onClick={onMobileClose} />
        <div className="fixed left-0 top-10 bottom-0 w-60 z-50 md:hidden">{sidebarContent}</div>
      </>
    );
  }

  // Desktop
  return (
    <div
      className="hidden md:flex shrink-0 transition-all duration-200"
      style={{ width: collapsed ? 64 : 208 }}
    >
      {sidebarContent}
    </div>
  );
}
