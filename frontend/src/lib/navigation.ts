/**
 * The one definition of the app's pages: place, name, icon and read permission. The sidebar, the Settings page,
 * Ctrl K and the breadcrumb are built from it, so a page has one place and one name everywhere, and a link shows
 * only for users who may read the page. `npm run check:routes` compares it with
 * the page files, backend/tests/test_navigation_permissions.py with the permissions of the API routes.
 */
import {
  Activity, AlertTriangle, BarChart3, Bell, BellRing, Bug, Clock, Database, Download, FileText, FolderTree, GitCompare, HardDrive,
  Key, Layers, LayoutDashboard, Link as LinkIcon, ListChecks, Lock, Monitor, Network, Package, Radar, Rocket, Scale,
  ScrollText, Server, Settings, Shield, ShieldCheck, Terminal, TreePine, Users, Wrench, Zap, type LucideIcon,
} from "lucide-react";

export type NavGroupId = "Fleet" | "Deploy" | "Secure" | "Operate" | "Provision" | "Admin";
export type SettingsGroupId = "access" | "deployment" | "vulnerabilities" | "notifications" | "data";

export interface AppPage {
  path: string;
  /** locale key of the page's name */
  labelKey: string;
  /** what the user needs to read the page: the permissions of the API routes it cannot do without (all of them) */
  permission?: string[];
  icon?: LucideIcon;
  /** its place: an entry of a sidebar group ("top": above the groups), a card on the Settings page, or below another page */
  group?: NavGroupId | "top";
  settings?: SettingsGroupId;
  parent?: string;
  /** locale key of the line next to the name on the Settings page */
  textKey?: string;
}

/** Sidebar groups in their order */
export const NAV_GROUPS: { id: NavGroupId; labelKey: string; icon: LucideIcon }[] = [
  { id: "Fleet", labelKey: "navGroups.fleet", icon: Server },
  { id: "Deploy", labelKey: "navGroups.deploy", icon: Package },
  { id: "Secure", labelKey: "navGroups.secure", icon: ShieldCheck },
  { id: "Operate", labelKey: "navGroups.operate", icon: Activity },
  { id: "Provision", labelKey: "navGroups.provision", icon: Network },
  { id: "Admin", labelKey: "navGroups.admin", icon: Settings },
];

export const SETTINGS_GROUPS: { id: SettingsGroupId; labelKey: string }[] = [
  { id: "access", labelKey: "settingsPage.groups.access" },
  { id: "deployment", labelKey: "settingsPage.groups.deployment" },
  { id: "vulnerabilities", labelKey: "settingsPage.groups.vulnerabilities" },
  { id: "notifications", labelKey: "settingsPage.groups.notifications" },
  { id: "data", labelKey: "settingsPage.groups.data" },
];

/** Every page with a fixed address. Entries of a sidebar group are in the order of the menu. */
export const PAGES: AppPage[] = [
  { path: "/", labelKey: "nav.dashboard", icon: LayoutDashboard, group: "top" },
  { path: "/tasks", labelKey: "nav.tasks", icon: AlertTriangle, group: "top" },

  { path: "/nodes", labelKey: "nav.nodes", icon: Server, group: "Fleet", permission: ["nodes:read"] },
  { path: "/groups", labelKey: "nav.groups", icon: FolderTree, group: "Fleet", permission: ["groups:read"] },
  { path: "/hardware", labelKey: "nav.hardware", icon: HardDrive, group: "Fleet", permission: ["hardware:read"] },
  { path: "/clusters", labelKey: "nav.clusters", icon: Network, group: "Fleet", permission: ["inventory:read"] },
  { path: "/discovered", labelKey: "nav.discovered", icon: Radar, group: "Fleet", permission: ["discovery:read"] },

  { path: "/packages", labelKey: "nav.packages", icon: Package, group: "Deploy", permission: ["packages:read"] },
  { path: "/repo", labelKey: "nav.repo", icon: HardDrive, group: "Deploy", permission: ["packages:read"] },
  { path: "/deployments", labelKey: "nav.deployments", icon: Rocket, group: "Deploy", permission: ["deployments:read"] },
  { path: "/jobs", labelKey: "nav.jobs", icon: Zap, group: "Deploy", permission: ["jobs:read"] },
  { path: "/software-compare", labelKey: "nav.compare", icon: GitCompare, group: "Deploy", permission: ["nodes:read"] },
  { path: "/metering", labelKey: "nav.metering", icon: BarChart3, group: "Deploy", permission: ["nodes:read"] },

  { path: "/security", labelKey: "nav.securityOverview", icon: ShieldCheck, group: "Secure", permission: ["eventlog:read"] },
  { path: "/security/findings", labelKey: "nav.findings", icon: Bug, group: "Secure", permission: ["alerts:read"] },
  { path: "/events", labelKey: "nav.events", icon: Activity, group: "Secure", permission: ["eventlog:read"] },
  { path: "/security/profiles", labelKey: "nav.monitoringProfiles", icon: Shield, group: "Secure", permission: ["compliance:read"] },
  { path: "/security/rules", labelKey: "nav.behaviorRules", icon: Shield, group: "Secure", permission: ["settings:read"] },
  { path: "/security/policies", labelKey: "nav.securityPolicies", icon: Shield, group: "Secure", permission: ["compliance:read"] },
  { path: "/vulnerabilities", labelKey: "nav.vulnerabilities", icon: Bug, group: "Secure", permission: ["vulnerabilities:read"] },
  { path: "/remediation", labelKey: "nav.remediation", icon: Wrench, group: "Secure", permission: ["jobs:read", "packages:read", "settings:read"] },
  { path: "/compliance", labelKey: "nav.compliance", icon: ShieldCheck, group: "Secure", permission: ["compliance:read"] },
  { path: "/security/posture", labelKey: "nav.configPosture", icon: Shield, group: "Secure", permission: ["compliance:read", "nodes:read"] },
  { path: "/security/audit-log", labelKey: "nav.accessAudit", icon: Shield, group: "Secure", permission: ["eventlog:read"] },
  { path: "/security/evidence", labelKey: "nav.evidence", icon: Shield, group: "Secure", permission: ["compliance:read"] },

  { path: "/patches", labelKey: "nav.patches", icon: ShieldCheck, group: "Operate", permission: ["packages:read"] },
  { path: "/patches/updates", labelKey: "nav.fleetUpdates", icon: ListChecks, group: "Operate", permission: ["packages:read"] },
  { path: "/patches/linux-rules", labelKey: "nav.linuxRules", icon: Scale, group: "Operate", permission: ["packages:read"] },
  { path: "/patches/explorer", labelKey: "nav.patchExplorer", icon: TreePine, group: "Operate", permission: ["packages:read"] },
  { path: "/performance", labelKey: "nav.performance", icon: Activity, group: "Operate", permission: ["nodes:read"] },
  { path: "/reports", labelKey: "nav.reports", icon: FileText, group: "Operate", permission: ["reports:read"] },
  { path: "/query", labelKey: "nav.queryEngine", icon: Terminal, group: "Operate", permission: ["query:execute"] },

  { path: "/provisioning", labelKey: "nav.provisioning", icon: Network, group: "Provision", permission: ["nodes:read", "settings:read"] },
  { path: "/content", labelKey: "nav.contentLifecycle", icon: Layers, group: "Provision", permission: ["settings:read"] },
  { path: "/sql", labelKey: "nav.sql", icon: Database, group: "Provision", permission: ["settings:read"] },
  { path: "/services", labelKey: "nav.services", icon: LinkIcon, group: "Provision", permission: ["settings:read"] },

  { path: "/admin/agents", labelKey: "nav.agentMonitor", icon: Monitor, group: "Admin", permission: ["settings:read"] },
  // shows when the user may read one of its pages (canOpen)
  { path: "/settings", labelKey: "nav.settings", icon: Settings, group: "Admin" },

  // Settings: the page sorts its groups and cards by name, in the user's language
  { path: "/api-keys", labelKey: "settingsPage.links.apiKeys", textKey: "settingsPage.links.apiKeysText", icon: Key, settings: "access", permission: ["api-keys:read"] },
  { path: "/settings/enrollment", labelKey: "enrollment.title", textKey: "enrollment.description", icon: Key, settings: "access", permission: ["settings:read"] },
  { path: "/settings/security", labelKey: "settingsPage.links.security", textKey: "settingsPage.links.securityText", icon: Lock, settings: "access", permission: ["settings:write"] },
  { path: "/users", labelKey: "settingsPage.links.users", textKey: "settingsPage.links.usersText", icon: Users, settings: "access", permission: ["users:read"] },
  { path: "/settings/discovery", labelKey: "discovery.settingsTitle", textKey: "discovery.settingsDescription", icon: Network, settings: "deployment", permission: ["discovery:read"] },
  { path: "/settings/failover-clusters", labelKey: "settingsPage.links.failoverClusters", textKey: "settingsPage.links.failoverClustersText", icon: Network, settings: "deployment", permission: ["inventory:read"] },
  { path: "/settings/maintenance-windows", labelKey: "settingsPage.links.maintenance", textKey: "settingsPage.links.maintenanceText", icon: Clock, settings: "deployment", permission: ["settings:read"] },
  { path: "/settings/windows-update", labelKey: "auOptions.title", textKey: "auOptions.linkText", icon: Download, settings: "deployment", permission: ["packages:read"] },
  { path: "/settings/provisioning", labelKey: "settingsPage.links.provisioning", textKey: "settingsPage.links.provisioningText", icon: Rocket, settings: "deployment", permission: ["settings:read"] },
  { path: "/settings/mitigations", labelKey: "settingsPage.links.mitigations", textKey: "settingsPage.links.mitigationsText", icon: ShieldCheck, settings: "vulnerabilities", permission: ["vulnerabilities:read"] },
  { path: "/settings/vulnerability-mappings", labelKey: "settingsPage.links.vulnMatching", textKey: "settingsPage.links.vulnMatchingText", icon: Bug, settings: "vulnerabilities", permission: ["settings:write"] },
  { path: "/alerts", labelKey: "settingsPage.links.alerts", textKey: "settingsPage.links.alertsText", icon: Bell, settings: "notifications", permission: ["alerts:read"] },
  { path: "/settings/device-notifications", labelKey: "settingsPage.links.deviceNotifications", textKey: "settingsPage.links.deviceNotificationsText", icon: BellRing, settings: "notifications", permission: ["settings:read"] },
  { path: "/audit", labelKey: "settingsPage.links.audit", textKey: "settingsPage.links.auditText", icon: Shield, settings: "data", permission: ["audit:read"] },
  { path: "/settings/logging", labelKey: "settingsPage.links.logging", textKey: "settingsPage.links.loggingText", icon: ScrollText, settings: "data", permission: ["settings:read"] },
  { path: "/settings/retention", labelKey: "settingsPage.links.retention", textKey: "settingsPage.links.retentionText", icon: Database, settings: "data", permission: ["compliance:read"] },

  // Pages below another page: reached from there, not in a menu
  { path: "/settings/discovery/rules", labelKey: "discovered.rules.title", parent: "/settings/discovery", permission: ["discovery:read"] },
  { path: "/settings/discovery/ignore", labelKey: "discovered.ignoreRules.title", parent: "/settings/discovery", permission: ["discovery:read"] },
  { path: "/settings/discovery/eol", labelKey: "discovered.eol.overrides", parent: "/settings/discovery", permission: ["discovery:read"] },
  { path: "/settings/discovery/ad", labelKey: "discovery.adTitle", parent: "/settings/discovery", permission: ["discovery:read"] },
  { path: "/settings/discovery/neighbors", labelKey: "discovery.passive", parent: "/settings/discovery", permission: ["discovery:read"] },
  { path: "/settings/discovery/probe", labelKey: "discovery.active", parent: "/settings/discovery", permission: ["discovery:read"] },
  { path: "/settings/discovery/push", labelKey: "discovery.clientPush", parent: "/settings/discovery", permission: ["discovery:read"] },
  { path: "/settings/discovery/host-keys", labelKey: "discovery.hostKeys.title", parent: "/settings/discovery", permission: ["discovery:read"] },
  { path: "/settings/discovery/reference", labelKey: "discovered.data.title", parent: "/settings/discovery", permission: ["discovery:read"] },
  { path: "/baselines/templates", labelKey: "routes.baselineTemplates", parent: "/compliance", permission: ["compliance:read"] },
  { path: "/compliance/baselines/new", labelKey: "routes.newComplianceBaseline", parent: "/compliance", permission: ["compliance:read"] },
  { path: "/compliance/drift", labelKey: "routes.complianceDrift", parent: "/compliance", permission: ["compliance:read"] },
  { path: "/deployments/mssql", labelKey: "routes.mssqlDeployments", parent: "/deployments", permission: ["settings:read"] },
  { path: "/patches/catalog", labelKey: "routes.patchCatalog", parent: "/patches", permission: ["packages:read"] },
  { path: "/patches/deployments/new", labelKey: "routes.newPatchDeployment", parent: "/patches", permission: ["packages:read"] },
  { path: "/provisioning/admin", labelKey: "routes.provisioningAdmin", parent: "/provisioning", permission: ["settings:read"] },
  { path: "/reports/backup-ampel", labelKey: "routes.backupStatus", parent: "/reports", permission: ["reports:read"] },
  { path: "/security/activity", labelKey: "routes.securityActivity", parent: "/security", permission: ["eventlog:read"] },
  { path: "/security/detection-rules", labelKey: "routes.detectionRules", parent: "/security/rules", permission: ["settings:read"] },
  { path: "/vulnerabilities/review", labelKey: "vulnReview.title", parent: "/vulnerabilities", permission: ["settings:write"] },

  // No place in the menu: reached from the account menu, or a redirect that needs a server page
  { path: "/change-password", labelKey: "account.changePassword" },
  { path: "/login", labelKey: "routes.login" },
  // reached from the bell and Ctrl K; shows each kind of notification to those who may read it
  { path: "/notifications", labelKey: "widgets.notifications.title", textKey: "palette.items.navNotifications.subtitle", icon: Bell },
  { path: "/security/events", labelKey: "nav.events", parent: "/events", permission: ["eventlog:read"] },
];

const BY_PATH = new Map(PAGES.map((page) => [page.path, page]));

export const findPage = (path: string): AppPage | undefined => BY_PATH.get(path);

export interface NavAccess {
  hasPermission: (permission: string) => boolean;
  /** Settings -> Failover clusters: whether Fleet -> Clusters shows */
  clustersShown: boolean;
}

/** May the user read the page? Settings: one of its pages is enough. */
export function canOpen(page: AppPage, access: NavAccess): boolean {
  if (page.path === "/settings") return PAGES.some((p) => p.settings && canOpen(p, access));
  return (page.permission ?? []).every(access.hasPermission);
}

/** The pages with an entry in the sidebar or on the Settings page that this user sees. */
export const visiblePages = (access: NavAccess): AppPage[] =>
  PAGES.filter((page) => (page.group || page.settings) && canOpen(page, access) && (page.path !== "/clusters" || access.clustersShown));

/** The page is `href` or one below it, by whole path segments: /reports is not under /repo. */
export function isUnder(pathname: string | null | undefined, href: string): boolean {
  if (!pathname) return false;
  if (href === "/") return pathname === "/";
  return pathname === href || pathname.startsWith(`${href}/`);
}

/** The page that is open, or the closest one above it (/nodes/<id> -> /nodes). */
export function closestPage(pathname: string): AppPage | undefined {
  for (let path = pathname; path; path = path.slice(0, path.lastIndexOf("/"))) {
    const page = BY_PATH.get(path);
    if (page) return page;
  }
  return undefined;
}

/** The pages from the menu entry down to this page, by place: Settings, Discovery settings, Probes. */
export function pageTrail(page: AppPage): AppPage[] {
  const parent = page.settings ? "/settings" : page.parent;
  const above = parent ? BY_PATH.get(parent) : undefined;
  return above ? [...pageTrail(above), page] : [page];
}
