"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, useEffect } from "react";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { useNavBadges } from "@/hooks/useNavBadges";
import { useClusterSetting } from "@/lib/cluster-setting";
import {
  ChevronLeft,
  ListChecks,
  ChevronRight,
  LayoutDashboard,
  AlertTriangle,
  Server,
  FolderTree,
  HardDrive,
  Package,
  Rocket,
  Zap,
  GitCompare,
  Database,
  Link as LinkIcon,
  Network,
  Bug,
  Wrench,
  ShieldCheck,
  Shield,
  Activity,
  Bell,
  FileText,
  Users,
  ScrollText,
  KeyRound,
  Settings,
  Monitor,
  Terminal,
  BarChart3,
  Layers,
  X,
  TreePine,
  Scale,
  type LucideIcon,
} from "lucide-react";

interface NavItem {
  href: string;
  labelKey: string;
  icon: LucideIcon;
  permission?: string;
  adminOnly?: boolean;
  /** Further pages that belong to this entry (marked active there). */
  also?: string[];
  section?: string;
  roles?: string[];
}

interface NavGroup {
  /** internal id (badges, keys); the shown name is labelKey */
  id: string;
  labelKey: string;
  icon: LucideIcon;
  items: NavItem[];
  roles?: string[];
}

const navGroups: NavGroup[] = [
  {
    id: "Fleet",
    labelKey: "navGroups.fleet",
    icon: Server,
    roles: ["admin", "operator", "auditor", "viewer"],
    items: [
      { href: "/nodes", labelKey: "nav.nodes", icon: Server, permission: "nodes:read" },
      { href: "/groups", labelKey: "nav.groups", icon: FolderTree, permission: "groups:read" },
      { href: "/hardware", labelKey: "nav.hardware", icon: HardDrive, permission: "nodes:read" },
      { href: "/clusters", labelKey: "nav.clusters", icon: Network, permission: "inventory:read" },
      { href: "/discovered-systems", labelKey: "nav.discovered", icon: Monitor, permission: "nodes:read" },
    ],
  },
  {
    id: "Deploy",
    labelKey: "navGroups.deploy",
    icon: Package,
    roles: ["admin", "operator", "auditor", "viewer"],
    items: [
      { href: "/packages", labelKey: "nav.packages", icon: Package, permission: "packages:read" },
      { href: "/repo", labelKey: "nav.repo", icon: HardDrive, permission: "packages:read" },
      { href: "/deployments", labelKey: "nav.deployments", icon: Rocket, permission: "deployments:read" },
      { href: "/jobs", labelKey: "nav.jobs", icon: Zap, permission: "jobs:read" },
      { href: "/software-compare", labelKey: "nav.compare", icon: GitCompare, permission: "nodes:read" },
      { href: "/metering", labelKey: "nav.metering", icon: BarChart3, permission: "nodes:read" },
    ],
  },
  {
    id: "Secure",
    labelKey: "navGroups.secure",
    icon: ShieldCheck,
    roles: ["admin", "operator", "auditor"],
    items: [
      { href: "/security", labelKey: "nav.securityOverview", icon: ShieldCheck },
      { href: "/security/findings", labelKey: "nav.findings", icon: Bug },
      { href: "/events", labelKey: "nav.events", icon: Activity, permission: "eventlog:read" },
      { href: "/security/profiles", labelKey: "nav.monitoringProfiles", icon: Shield },
      { href: "/security/rules", labelKey: "nav.behaviorRules", icon: Shield },
      { href: "/security/policies", labelKey: "nav.securityPolicies", icon: Shield },
      { href: "/vulnerabilities", labelKey: "nav.vulnerabilities", icon: Bug },
      { href: "/remediation", labelKey: "nav.remediation", icon: Wrench },
      { href: "/compliance", labelKey: "nav.compliance", icon: ShieldCheck },
      { href: "/security/posture", labelKey: "nav.configPosture", icon: Shield },
      { href: "/security/audit-log", labelKey: "nav.accessAudit", icon: Shield },
      { href: "/security/evidence", labelKey: "nav.evidence", icon: Shield },
    ],
  },
  {
    id: "Operate",
    labelKey: "navGroups.operate",
    icon: Activity,
    roles: ["admin", "operator", "auditor"],
    items: [
      { href: "/patches", labelKey: "nav.patches", icon: ShieldCheck, permission: "nodes:read", roles: ["admin", "operator"] },
      { href: "/patches/updates", labelKey: "nav.fleetUpdates", icon: ListChecks, permission: "packages:read", roles: ["admin", "operator"] },
      { href: "/patches/linux-rules", labelKey: "nav.linuxRules", icon: Scale, permission: "packages:read", roles: ["admin", "operator"] },
      { href: "/patches/explorer", labelKey: "nav.patchExplorer", icon: TreePine, permission: "nodes:read", roles: ["admin", "operator"] },
      { href: "/performance", labelKey: "nav.performance", icon: Activity, permission: "nodes:read", roles: ["admin", "operator"] },
      { href: "/alerts", labelKey: "nav.alerts", icon: Bell, permission: "alerts:read", roles: ["operator"] },
      { href: "/reports", labelKey: "nav.reports", icon: FileText, permission: "nodes:read", roles: ["admin", "operator", "auditor"] },
      { href: "/query", labelKey: "nav.queryEngine", icon: Terminal, permission: "query:execute", roles: ["admin", "operator"] },
    ],
  },
  {
    id: "Provision",
    labelKey: "navGroups.provision",
    icon: Network,
    roles: ["admin"],
    items: [
      { href: "/provisioning", labelKey: "nav.provisioning", icon: Network, permission: "services:read" },
      { href: "/content", labelKey: "nav.contentLifecycle", icon: Layers, permission: "services:read" },
      { href: "/sql", labelKey: "nav.sql", icon: Database, permission: "services:read" },
      { href: "/services", labelKey: "nav.services", icon: LinkIcon, permission: "services:read" },
    ],
  },
  {
    id: "Admin",
    labelKey: "navGroups.admin",
    icon: Settings,
    roles: ["admin", "auditor"],
    items: [
      // Each page in one place: Users, API keys, Audit, Provisioning, Retention, Logging, ... are on the
      // grouped Settings page, and Settings stays marked while one of them is open. Auditors cannot open
      // Settings, so they keep their direct Audit link.
      { href: "/admin/agents", labelKey: "nav.agentMonitor", icon: Monitor, permission: "admin:read", adminOnly: true, roles: ["admin"] },
      { href: "/audit", labelKey: "nav.audit", icon: ScrollText, permission: "audit:read", roles: ["auditor"] },
      { href: "/settings", labelKey: "nav.settings", icon: Settings, roles: ["admin"], also: ["/users", "/api-keys", "/audit", "/alerts"] },
    ],
  },
];

// Standalone items (no sub-items)
const standaloneItems: { href: string; labelKey: string; icon: LucideIcon }[] = [
  { href: "/", labelKey: "nav.dashboard", icon: LayoutDashboard },
  { href: "/tasks", labelKey: "nav.tasks", icon: AlertTriangle },
];

const STORAGE_KEY = "octofleet-sidebar-collapsed";

/** The page is `href` or one below it, by whole path segments: /reports is not under /repo. */
export function isUnder(pathname: string | null | undefined, href: string): boolean {
  if (!pathname) return false;
  if (href === "/") return pathname === "/";
  return pathname === href || pathname.startsWith(`${href}/`);
}

/** The entry is active on its own page and on the pages listed in its also. */
function isItemActive(pathname: string | null | undefined, item: { href: string; also?: string[] }): boolean {
  return isUnder(pathname, item.href) || (item.also ?? []).some((href) => isUnder(pathname, href));
}

export function AppSidebar({ mobileOpen, onMobileClose }: { mobileOpen?: boolean; onMobileClose?: () => void }) {
  const pathname = usePathname();
  const { hasPermission, isAdmin, getRole } = useAuth();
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

  // Filter items by permissions and roles
  const userRole = getRole();
  const filterItems = (items: NavItem[]) =>
    items.filter((item) => {
      if (item.adminOnly && !isAdmin()) return false;
      if (item.permission && !hasPermission(item.permission)) return false;
      if (item.roles && !item.roles.includes(userRole)) return false;
      if (item.href === "/clusters" && !clusterSetting?.shown) return false;
      return true;
    });

  // Find active group
  const activeGroup = navGroups.find((group) =>
    (!group.roles || group.roles.includes(userRole)) &&
    filterItems(group.items).some((item) => isItemActive(pathname, item))
  );

  const isStandaloneActive = (href: string) =>
    isUnder(pathname, href);

  const isGroupActive = (group: NavGroup) =>
    filterItems(group.items).some((item) => isItemActive(pathname, item));

  const activeSubItems = activeGroup ? filterItems(activeGroup.items) : [];
  const activeSubHref = activeSubItems
    .filter((item) => isItemActive(pathname, item))
    .reduce<string | null>((best, item) => (!best || item.href.length > best.length ? item.href : best), null);

  // Badge counts per group and per sub-item
  // (each with a tooltip saying what it counts)
  type NavBadge = { count: number; variant: "critical" | "warning"; title: string };
  const groupBadges: Record<string, NavBadge> = {};
  const findingsTitle = t("nav.badges.findings", { count: badges.findings });
  if (badges.findings > 0) groupBadges["Secure"] = { count: badges.findings, variant: "critical", title: findingsTitle };
  const itemBadges: Record<string, NavBadge> = {};
  if (badges.failedJobs > 0) itemBadges["/jobs"] = { count: badges.failedJobs, variant: "warning", title: t("nav.badges.failedJobs", { count: badges.failedJobs }) };
  if (badges.alerts > 0) itemBadges[userRole === "operator" ? "/alerts" : "/settings"] = { count: badges.alerts, variant: "warning", title: t("nav.badges.alertsNotSent", { count: badges.alerts }) };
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
          <Link href="/" className="flex items-center gap-2 hover:opacity-80 transition-opacity">
            <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="22" height="22" style={{ imageRendering: "pixelated" }}>
              <rect x="12" y="4" width="8" height="2" fill="#9333ea" />
              <rect x="10" y="6" width="12" height="2" fill="#9333ea" />
              <rect x="9" y="8" width="14" height="4" fill="#9333ea" />
              <rect x="10" y="12" width="12" height="2" fill="#9333ea" />
              <rect x="11" y="9" width="2" height="2" fill="#ffffff" />
              <rect x="19" y="9" width="2" height="2" fill="#ffffff" />
              <rect x="12" y="10" width="1" height="1" fill="#000000" />
              <rect x="20" y="10" width="1" height="1" fill="#000000" />
              <rect x="8" y="14" width="2" height="4" fill="#a855f7" />
              <rect x="6" y="18" width="2" height="4" fill="#a855f7" />
              <rect x="11" y="14" width="2" height="4" fill="#a855f7" />
              <rect x="10" y="18" width="2" height="4" fill="#a855f7" />
              <rect x="14" y="14" width="4" height="4" fill="#a855f7" />
              <rect x="14" y="18" width="4" height="4" fill="#a855f7" />
              <rect x="19" y="14" width="2" height="4" fill="#a855f7" />
              <rect x="20" y="18" width="2" height="4" fill="#a855f7" />
              <rect x="22" y="14" width="2" height="4" fill="#a855f7" />
              <rect x="24" y="18" width="2" height="4" fill="#a855f7" />
            </svg>
            <span className="bg-gradient-to-r from-purple-400 to-purple-600 bg-clip-text text-transparent font-bold text-sm">
              Octofleet{/* i18n-ignore */}
            </span>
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
        {standaloneItems.map(({ href, labelKey, icon: Icon }) => {
          const active = isStandaloneActive(href);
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
        {navGroups.map((group) => {
          if (group.roles && !group.roles.includes(userRole)) return null;
          const visible = filterItems(group.items);
          if (visible.length === 0) return null;
          const active = isGroupActive(group);
          const Icon = group.icon;
          // Primary item links to first sub-item
          const primaryHref = visible[0].href;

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
        {activeSubItems.length > 0 && (
          <>
            <div className="border-t border-border my-2" />
            {!collapsed && activeGroup && (
              <div className="px-3 py-1 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                {t(activeGroup.labelKey)}
              </div>
            )}
            {activeSubItems.map((item) => {
              // the most specific entry only: /patches/explorer is not also /patches
              const itemActive = item.href === activeSubHref;
              const ItemIcon = item.icon;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  onClick={onMobileClose}
                  aria-current={itemActive ? "page" : undefined}
                  title={collapsed ? ((() => { const v = t(item.labelKey); return v && !v.includes('.') ? v : item.labelKey.split('.').pop(); })()) : undefined}
                  className={`flex items-center gap-3 h-9 rounded-lg mb-0.5 transition-colors ${
                    collapsed ? "justify-center px-0" : "px-3 pl-5"
                  } ${
                    itemActive
                      ? "bg-cyan-500/10 text-cyan-400"
                      : "text-muted-foreground hover:bg-muted hover:text-foreground"
                  }`}
                >
                  <ItemIcon className="h-4 w-4 shrink-0" />
                  {!collapsed && <span className="text-sm truncate">{(() => { const v = t(item.labelKey); return v && !v.includes('.') ? v : item.labelKey.split('.').pop(); })()}</span>}
                  {!collapsed && itemBadges[item.href] && (
                    <BadgePill {...itemBadges[item.href]} />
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
