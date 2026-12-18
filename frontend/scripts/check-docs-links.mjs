#!/usr/bin/env node
// Guard: every link to the repository's docs resolves. The UI links help texts to GitHub
// (https://github.com/BenediktSchackenberg/octofleet/blob/main/<path>#<heading>); a moved page or a renamed heading
// would send the admin to a 404 or to the top of a long page. This checks, against the files of this checkout:
//   - every such link in frontend/src (also `${REPO_DOCS}/<path>` with REPO_DOCS the repository's blob/main URL):
//     the file exists and, with a #fragment, the file has a heading with that anchor;
//   - every relative link in docs/discovery/*.md and the old discovery pages that point there;
//   - in every other Markdown file of the repository, the relative links into docs/discovery or to an old page.
// Anchors follow GitHub's rule: the heading text in lower case, markup and punctuation out, spaces to "-", a repeated
// heading gets "-1", "-2", ...
// usage: node scripts/check-docs-links.mjs [repository root]   (default: the parent of frontend/)
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";

const root = resolve(process.argv[2] ?? new URL("../..", import.meta.url).pathname);
const BLOB = "https://github.com/BenediktSchackenberg/octofleet/blob/main/";
const problems = [];
let checked = 0;

export function anchorsOf(file) {
  const seen = new Map();
  const out = new Set();
  let fence = false;
  for (const line of readFileSync(file, "utf8").split("\n")) {
    if (line.startsWith("```")) fence = !fence;
    const m = !fence && /^(#{1,6}) (.*)$/.exec(line);
    if (!m) continue;
    const text = m[2].trim().replace(/\[([^\]]*)\]\([^)]*\)/g, "$1").replace(/[`*]/g, "").toLowerCase();
    const slug = text.replace(/[^\p{L}\p{N}\-_ ]/gu, "").replace(/ /g, "-");
    const n = seen.get(slug) ?? 0;
    seen.set(slug, n + 1);
    out.add(n === 0 ? slug : `${slug}-${n}`);
  }
  return out;
}

const anchorCache = new Map();
function check(target, where) {
  checked += 1;
  const [path, fragment] = target.split("#");
  if (!existsSync(path) || !statSync(path).isFile()) {
    problems.push(`${where}: ${relative(root, path) || path} does not exist`);
    return;
  }
  if (!fragment || !path.endsWith(".md")) return;
  if (!anchorCache.has(path)) anchorCache.set(path, anchorsOf(path));
  if (!anchorCache.get(path).has(decodeURIComponent(fragment))) {
    problems.push(`${where}: ${relative(root, path)} has no heading #${fragment}`);
  }
}

const walk = (dir, test, found = []) => {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (name === "node_modules" || name.startsWith(".")) continue;
    if (statSync(path).isDirectory()) walk(path, test, found);
    else if (test(name)) found.push(path);
  }
  return found;
};

// 1. the UI's links into the repository
for (const file of walk(join(root, "frontend/src"), (n) => /\.(ts|tsx|js|jsx|mjs|json)$/.test(n))) {
  const text = readFileSync(file, "utf8");
  const base = /REPO_DOCS\s*=\s*["'`]([^"'`]+)["'`]/.exec(text)?.[1];
  const links = [...text.matchAll(/https:\/\/github\.com\/BenediktSchackenberg\/octofleet\/blob\/main\/([^"'`\s)<>]+)/g)].map((m) => m[1]);
  if (base === BLOB.replace(/\/$/, "")) {
    links.push(...[...text.matchAll(/\$\{REPO_DOCS\}\/([^"'`\s)<>]+)/g)].map((m) => m[1]));
  }
  text.split("\n").forEach((line, i) => {
    for (const link of links) if (line.includes(link)) check(join(root, link), `${relative(root, file)}:${i + 1}`);
  });
}

// 2. the discovery docs' own links (relative), and the old pages that point to them
const docs = join(root, "docs");
const pages = existsSync(join(docs, "discovery")) ? walk(join(docs, "discovery"), (n) => n.endsWith(".md")) : [];
for (const old of ["agentless-discovery.md", "client-push-guide.md", "discovery-operations.md"]) {
  if (existsSync(join(docs, old))) pages.push(join(docs, old));
}
// 3. every other Markdown file of the repository (README.md, linux-agent/README.md, docs/*.md ...): its relative links
//    that point into docs/discovery or to an old discovery page (a moved heading is a dead anchor there too)
const intoDiscovery = (path) =>
  path.startsWith(join(docs, "discovery") + "/") ||
  ["agentless-discovery.md", "client-push-guide.md", "discovery-operations.md"].some((o) => path === join(docs, o));
const others = walk(root, (n) => n.endsWith(".md")).filter((f) => !pages.includes(f));
for (const file of [...pages, ...others]) {
  const own = pages.includes(file);
  let fence = false;
  readFileSync(file, "utf8").split("\n").forEach((line, i) => {
    if (line.startsWith("```")) fence = !fence;
    if (fence) return;
    for (const m of line.matchAll(/\]\(([^)\s]+)\)/g)) {
      const target = m[1];
      if (/^[a-z]+:/.test(target)) continue;
      const [path, fragment] = target.split("#");
      if (!own && (!path || !intoDiscovery(resolve(dirname(file), path)))) continue;
      check(path ? resolve(dirname(file), path) + (fragment ? `#${fragment}` : "") : `${file}#${fragment}`,
        `${relative(root, file)}:${i + 1}`);
    }
  });
}

if (problems.length) {
  console.error(`Docs links: ${problems.length} of ${checked} do not resolve:`);
  for (const p of problems) console.error(`  ${p}`);
  process.exit(1);
}
console.log(`Docs links check passed: ${checked} links resolve to a file and heading`);
