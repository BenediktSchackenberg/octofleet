/**
 * The permissions a custom role can hold, by category - the same list as the server's
 * GET /api/v1/permissions/all (backend/routers/rbac.py ALL_PERMISSIONS): every permission a user
 * route checks, nothing else. The category names are in the locales (permissionCategories.<key>).
 */
export const PERMISSION_CATEGORIES: Record<string, string[]> = {
  nodes: ["nodes:read", "nodes:write", "nodes:delete", "nodes:reboot"],
  discovery: ["discovery:read", "discovery:manage", "discovery:push"],
  inventory: ["inventory:read", "hardware:read", "vulnerabilities:read"],
  groups: ["groups:read", "groups:write"],
  jobs: ["jobs:read", "jobs:create", "jobs:execute", "jobs:cancel"],
  packages: ["packages:read", "packages:write", "packages:deploy"],
  deployments: ["deployments:read", "deployments:write"],
  alerts: ["alerts:read", "alerts:write"],
  eventlog: ["eventlog:read"],
  compliance: ["compliance:read"],
  reports: ["reports:read", "reports:write"],
  query: ["query:execute"],
  terminal: ["terminal:read", "terminal:write"],
  settings: ["settings:read", "settings:write"],
  users: ["users:read", "users:write"],
  roles: ["roles:write"],
  apiKeys: ["api-keys:read", "api-keys:write"],
  audit: ["audit:read"],
  clusters: ["clusters:run"],
};

export const ALL_PERMISSIONS = Object.values(PERMISSION_CATEGORIES).flat();
