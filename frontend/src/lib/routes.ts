/**
 * Names of the app's pages, translated (fixed pages: lib/navigation.ts): used by the breadcrumb, "Recently opened" and the
 * command palette, so a page has the same name everywhere and follows the UI language.
 */

import { findPage } from "@/lib/navigation";

export type Translate = (key: string, params?: Record<string, string | number>) => string;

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
  const page = findPage(clean);
  if (page) return t(page.labelKey);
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
  const page = findPage(href);
  if (page) return t(page.labelKey);
  const segments = href.split("/").filter(Boolean);
  const last = segments[segments.length - 1] ?? "";
  if (segments.length === 2 && ENTITY_KEYS[segments[0]]) return name || decodeURIComponent(last);
  if (segments.length === 3 && ENTITY_KEYS[segments[0]] && SUBPAGE_KEYS[last]) return t(SUBPAGE_KEYS[last]);
  // /clusters/<id>/runs/<runId>: "Run", not the id
  if (segments.length === 4 && segments[0] === "clusters" && segments[2] === "runs") return t("routes.clusterRun");
  return humanize(last);
}
