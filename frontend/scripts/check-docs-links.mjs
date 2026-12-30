#!/usr/bin/env node
// Guard: every link to the repository's docs resolves and docs/ holds only current, indexed pages. The UI links help texts to GitHub
// (https://github.com/BenediktSchackenberg/octofleet/blob/main/<path>#<heading>); a moved page or a renamed heading
// would send the admin to a 404 or to the top of a long page. This checks, against the files of this checkout:
//   - every such link in frontend/src (also `${REPO_DOCS}/<path>` with REPO_DOCS the repository's blob/main URL):
//     the file exists and, with a #fragment, the file has a heading with that anchor;
//   - every relative link in docs/discovery/*.md and the old discovery pages that point there;
//   - in every other Markdown file of the repository, the relative links into docs/discovery or to an old page;
//   - in every Markdown file: every relative link and image resolves, and no literal "\n" stands outside code;
//   - every page under docs/ is in docs/README.md (docs/discovery/, patch-management/, cluster-runs/, agents/, configuration/, api/, security/ and vulnerabilities/ in their own README), every image there is used.
// Anchors follow GitHub's rule: the heading text in lower case, markup and punctuation out, spaces to "-", a repeated
// heading gets "-1", "-2", ...
// usage: node scripts/check-docs-links.mjs [repository root]   (default: the parent of frontend/)
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(process.argv[2] ?? fileURLToPath(new URL("../..", import.meta.url)));
const lines = (text) => text.split(/\r?\n/);
const BLOB = "https://github.com/BenediktSchackenberg/octofleet/blob/main/";
const problems = [];
let checked = 0;

export function anchorsOf(file) {
  const seen = new Map();
  const out = new Set();
  let fence = false;
  for (const line of lines(readFileSync(file, "utf8"))) {
    if (line.trimStart().startsWith("```")) fence = !fence;
    if (!fence) for (const a of line.matchAll(/<a (?:name|id)="([^"]+)"/g)) out.add(a[1]);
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
  if (existsSync(path) && statSync(path).isDirectory() && !fragment) return;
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
  lines(text).forEach((line, i) => {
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
  path.startsWith(join(docs, "discovery") + sep) ||
  ["agentless-discovery.md", "client-push-guide.md", "discovery-operations.md"].some((o) => path === join(docs, o));
const others = walk(root, (n) => n.endsWith(".md")).filter((f) => !pages.includes(f));
for (const file of [...pages, ...others]) {
  const own = pages.includes(file);
  let fence = false;
  lines(readFileSync(file, "utf8")).forEach((line, i) => {
    if (line.trimStart().startsWith("```")) fence = !fence;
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

// 4. every Markdown file of the repository: every relative link and image (`[..](path)`, `![..](path)`, `<img src>`,
//    `srcset`) points to a file that exists, a #fragment to a heading of it; no literal "\n" outside code (a text
//    that was written with escaped line breaks renders as one line with "\n" in it)
const allMd = walk(root, (n) => n.endsWith(".md"));
for (const file of allMd) {
  let fence = false;
  lines(readFileSync(file, "utf8")).forEach((line, i) => {
    if (line.trimStart().startsWith("```")) fence = !fence;
    if (fence) return;
    const where = `${relative(root, file)}:${i + 1}`;
    const prose = line.replace(/`[^`]*`/g, "");
    if (prose.includes("\\n")) problems.push(`${where}: a literal \\n outside code - write a real line break`);
    const targets = [...prose.matchAll(/\]\(([^)\s]+)\)/g), ...prose.matchAll(/\b(?:src|srcset)="([^"]+)"/g)].map((m) => m[1]);
    for (const target of targets) {
      if (/^[a-z]+:/.test(target)) continue;
      const [path, fragment] = target.split("#");
      if (!path) { if (fragment) check(`${file}#${fragment}`, where); continue; }
      const full = path.startsWith("/") ? join(root, path) : resolve(dirname(file), path);
      check(full + (fragment ? `#${fragment}` : ""), where);
    }
  });
}

// 5. every current page is in its index: docs/*.md in docs/README.md, the pages of a folder with its own
//    index (discovery, patch-management, cluster-runs, agents, configuration, api, security, vulnerabilities) in the README.md there
//    (the archive is not indexed page by page); every image or video under docs/ is used somewhere
const linkedFrom = (index) => {
  const out = new Set();
  for (const m of readFileSync(index, "utf8").matchAll(/\]\(([^)#\s]+)/g)) out.add(resolve(dirname(index), m[1]));
  return out;
};
const indexes = [[join(docs, "README.md"), (n) => n.endsWith(".md"), docs], [join(docs, "discovery", "README.md"), (n) => n.endsWith(".md"), join(docs, "discovery")],
  ...["patch-management", "cluster-runs", "agents", "configuration", "api", "security", "vulnerabilities"].map((d) => [join(docs, d, "README.md"), (n) => n.endsWith(".md"), join(docs, d)])];
for (const [index, test, dir] of indexes) {
  if (!existsSync(index)) { problems.push(`${relative(root, index)} is missing`); continue; }
  const linked = linkedFrom(index);
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (!statSync(path).isFile() || !test(name) || path === index) continue;
    if (!linked.has(path)) problems.push(`${relative(root, path)} is not in ${relative(root, index)} - add it there, or move it to docs/archive`);
  }
}
const media = walk(docs, (n) => /\.(png|jpe?g|gif|svg|webp|mp4)$/i.test(n)).filter((f) => !f.startsWith(join(docs, "archive") + sep));
if (media.length) {
  const texts = walk(root, (n) => /\.(md|tsx?|jsx?|html|mjs)$/.test(n)).map((f) => [f, readFileSync(f, "utf8")]);
  for (const file of media) {
    const used = texts.some(([f, text]) => f !== file &&
      (text.includes(relative(dirname(f), file).split(sep).join("/")) || text.includes(relative(root, file).split(sep).join("/"))));
    if (!used) problems.push(`${relative(root, file)} is used nowhere - remove it (it stays in the history)`);
  }
}

if (problems.length) {
  console.error(`Docs links: ${problems.length} of ${checked} do not resolve:`);
  for (const p of problems) console.error(`  ${p}`);
  process.exit(1);
}
console.log(`Docs check passed: ${checked} links resolve to a file and heading; every page is indexed, every image used, no literal \\n`);
