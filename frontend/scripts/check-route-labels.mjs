// Compares lib/navigation.ts, the one definition of the app's pages, with the page files: every page has one entry with
// a name in every language and a place, every entry has a page, and every redirect in next.config.ts ends on a page.
import { readFileSync, readdirSync } from "node:fs";
import { join, relative, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const app = join(root, "src", "app");
const source = readFileSync(join(root, "src", "lib", "navigation.ts"), "utf8");
const field = (line, name) => line.match(new RegExp(`\\b${name}: "([^"]+)"`))?.[1];
const entries = source.split("\n").filter((line) => /^\s*\{ path: "/.test(line)).map((line) => ({
  path: field(line, "path"), labelKey: field(line, "labelKey"), textKey: field(line, "textKey"), icon: /\bicon: /.test(line),
  group: field(line, "group"), settings: field(line, "settings"), parent: field(line, "parent"),
}));
const errors = [];
if (entries.length < 50) errors.push(`Only ${entries.length} pages found in lib/navigation.ts: one entry per line expected`);
const known = new Set(entries.map((entry) => entry.path));
if (known.size !== entries.length) errors.push("lib/navigation.ts: a page is listed twice");

function pages(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return pages(path);
    return entry.name === "page.tsx" ? [path] : [];
  });
}

const routes = new Set(pages(app).map((page) => `/${relative(app, dirname(page)).replaceAll("\\", "/")}`));
for (const route of routes) {
  if (!route.includes("[") && !known.has(route)) errors.push(`Page missing in lib/navigation.ts: ${route}`); // dynamic routes have their own label rules
}

const NO_PLACE = new Set(["/login", "/change-password", "/notifications"]);
for (const { path, group, settings, parent, icon } of entries) {
  if (!routes.has(path)) errors.push(`lib/navigation.ts: ${path} has no page`);
  const places = [group, settings, parent].filter(Boolean).length;
  if (places !== (NO_PLACE.has(path) ? 0 : 1)) errors.push(`lib/navigation.ts: ${path} needs one place (group, settings or parent), has ${places}`);
  if (parent && !known.has(parent)) errors.push(`lib/navigation.ts: ${path} is below ${parent}, which is not listed`);
  if ((group || settings) && !icon) errors.push(`lib/navigation.ts: ${path} is in a menu and needs an icon`);
}

const redirects = [...readFileSync(join(root, "next.config.ts"), "utf8").matchAll(/^\s*\["(\/[^"]*)", "(\/[^"?]*)[^"]*"\],$/gm)];
if (redirects.length === 0) errors.push("next.config.ts: no redirects found");
for (const [, from, to] of redirects) {
  if (routes.has(from)) errors.push(`next.config.ts: ${from} is redirected and has a page`);
  if (!routes.has(to)) errors.push(`next.config.ts: ${from} leads to ${to}, which has no page`);
}

const keys = [...source.matchAll(/\b(?:labelKey|textKey): "([^"]+)"/g)].map((match) => match[1]);
for (const locale of ["en", "de", "es"]) {
  const translations = JSON.parse(readFileSync(join(root, "src", "locales", `${locale}.json`), "utf8"));
  for (const key of new Set(keys)) {
    const value = key.split(".").reduce((node, part) => node?.[part], translations);
    if (typeof value !== "string" || !value) errors.push(`${locale}: ${key} is missing`);
  }
}

if (errors.length) {
  console.error(errors.join("\n"));
  process.exitCode = 1;
} else {
  console.log(`Pages checked: ${entries.length} in lib/navigation.ts, ${redirects.length} redirects, names in en/de/es`);
}
