/**
 * Names of the app's pages, translated: used by the breadcrumb, "Recently opened" and the
 * command palette, so a page has the same name everywhere and follows the UI language.
 */

export type Translate = (key: string, params?: Record<string, string | number>) => string;

/** Fixed pages → locale key (the sidebar's nav.* keys where there is one). */
const ROUTE_KEYS: Record<string, string> = {
  "/": "nav.dashboard",
  "/baselines": "nav.baselines",
  "/baselines/templates": "routes.baselineTemplates",
  "/change-password": "account.changePassword",
  "/compliance/baselines/new": "routes.newComplianceBaseline",
  "/compliance/drift": "routes.complianceDrift",
  "/dashboard": "nav.dashboard",
  "/deployments/mssql": "routes.mssqlDeployments",
  "/login": "routes.login",
  "/patches/catalog": "routes.patchCatalog",
  "/patches/deployments": "routes.patchDeployments",
  "/patches/deployments/new": "routes.newPatchDeployment",
  "/reports/backup-ampel": "routes.backupStatus",
  "/security/activity": "routes.securityActivity",
  "/security/detection-rules": "routes.detectionRules",
  "/security/monitoring": "routes.securityMonitoring",
  "/security/vulnerabilities": "nav.vulnerabilities",
  "/settings/maintenance-windows": "routes.maintenanceWindows",
  "/settings/windows-update": "auOptions.title",
  "/settings/security": "routes.securitySettings",
  "/settings/vulnerability-mappings": "routes.vulnerabilityMappings",
  "/settings/mitigations": "routes.mitigations",
  "/settings/failover-clusters": "settingsPage.links.failoverClusters",
  "/settings/discovery": "discovery.settingsTitle",
  "/settings/discovery/rules": "discovered.rules.title",
  "/settings/discovery/ignore": "discovered.ignoreRules.title",
  "/settings/discovery/eol": "discovered.eol.overrides",
  "/settings/discovery/ad": "discovery.adTitle",
  "/settings/discovery/neighbors": "discovery.passive",
  "/settings/discovery/probe": "discovery.active",
  "/settings/discovery/push": "discovery.clientPush",
  "/settings/discovery/host-keys": "discovery.hostKeys.title",
  "/settings/discovery/reference": "discovered.data.title",
  "/settings/enrollment": "enrollment.title",
  "/tasks": "nav.tasks",
  "/nodes": "nav.nodes",
  "/groups": "nav.groups",
  "/hardware": "nav.hardware",
  "/clusters": "nav.clusters",
  "/discovered": "nav.discovered",
  "/discovered-systems": "nav.discovered",
  "/without-agent": "nav.discovered",
  "/packages": "nav.packages",
  "/repo": "nav.repo",
  "/deployments": "nav.deployments",
  "/jobs": "nav.jobs",
  "/metering": "nav.metering",
  "/software-compare": "nav.compare",
  "/security": "nav.securityCenter",
  "/security/findings": "nav.findings",
  "/events": "nav.events",
  "/security/events": "nav.securityEvents",
  "/security/profiles": "nav.monitoringProfiles",
  "/security/rules": "nav.behaviorRules",
  "/security/policies": "nav.securityPolicies",
  "/security/posture": "nav.configPosture",
  "/security/file-audit": "nav.fileAudit",
  "/security/audit-log": "nav.accessAudit",
  "/security/evidence": "nav.evidence",
  "/security/retention": "nav.retention",
  "/settings/retention": "nav.retention",
  "/settings/logging": "nav.logging",
  "/settings/device-notifications": "nav.deviceNotifications",
  "/vulnerabilities": "nav.vulnerabilities",
  "/vulnerabilities/review": "vulnReview.title",
  "/remediation": "nav.remediation",
  "/compliance": "nav.compliance",
  "/patches": "nav.patches",
  "/patches/explorer": "nav.patchExplorer",
  "/patches/updates": "nav.fleetUpdates",
  "/patches/linux-rules": "nav.linuxRules",
  "/performance": "nav.performance",
  "/alerts": "nav.alerts",
  "/notifications": "widgets.notifications.title",
  "/eventlog": "nav.eventlog",
  "/reports": "nav.reports",
  "/query": "nav.queryEngine",
  "/services": "nav.services",
  "/provisioning": "nav.provisioning",
  "/provisioning/admin": "routes.provisioningAdmin",
  "/content": "nav.contentLifecycle",
  "/sql": "nav.sql",
  "/users": "nav.users",
  "/audit": "nav.audit",
  "/api-keys": "nav.apiKeys",
  "/settings": "nav.settings",
  "/settings/provisioning": "routes.provisioningSettings",
  "/admin/agents": "nav.agentMonitor",
};

/** Detail pages: /<segment>/<id> → "Node {name}", "Group {name}" … */
const ENTITY_KEYS: Record<string, string> = {
  nodes: "routes.node",
  packages: "routes.package",
  deployments: "routes.deployment",
  jobs: "routes.job",
  groups: "routes.group",
  services: "routes.service",
  clusters: "routes.cluster",
};

/** Subpages of a detail page: /nodes/<id>/<subpage>. */
const SUBPAGE_KEYS: Record<string, string> = {
  live: "routes.live",
  screen: "nodeDetail.screen",
  shell: "routes.shell",
  terminal: "routes.terminal",
  runs: "routes.clusterRuns",
};

function humanize(segment: string): string {
  return decodeURIComponent(segment).replace(/[-_]/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

/** Name of a page, e.g. "Nodes", "Node SRV-01" or "Node SRV-01 – Terminal". `name` is the entity's name if known. */
export function routeLabel(path: string, t: Translate, name?: string): string {
  const clean = path.split("?")[0];
  if (ROUTE_KEYS[clean]) return t(ROUTE_KEYS[clean]);
  const segments = clean.split("/").filter(Boolean);
  if (segments.length === 0) return t("nav.dashboard");
  const entityKey = ENTITY_KEYS[segments[0]];
  if (entityKey && segments[1]) {
    const label = t(entityKey, { name: name || decodeURIComponent(segments[1]) });
    if (!segments[2]) return label;
    const subKey = SUBPAGE_KEYS[segments[2]];
    return `${label} – ${subKey ? t(subKey) : humanize(segments[2])}`;
  }
  return humanize(segments[segments.length - 1]);
}

/** Label of one breadcrumb step; `href` is the path up to that step. */
export function crumbLabel(href: string, t: Translate, name?: string): string {
  if (ROUTE_KEYS[href]) return t(ROUTE_KEYS[href]);
  const segments = href.split("/").filter(Boolean);
  const last = segments[segments.length - 1] ?? "";
  if (segments.length === 2 && ENTITY_KEYS[segments[0]]) return name || decodeURIComponent(last);
  if (segments.length === 3 && ENTITY_KEYS[segments[0]] && SUBPAGE_KEYS[last]) return t(SUBPAGE_KEYS[last]);
  // /clusters/<id>/runs/<runId>: "Run", not the id
  if (segments.length === 4 && segments[0] === "clusters" && segments[2] === "runs") return t("routes.clusterRun");
  return humanize(last);
}
