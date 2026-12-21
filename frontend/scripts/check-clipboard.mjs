#!/usr/bin/env node
// Guard: navigator.clipboard exists only in a secure context (HTTPS or localhost), and Octofleet is often opened
// over plain HTTP on the LAN. Every copy goes through src/lib/clipboard.ts (copyText, with the execCommand
// fallback) or the CopyButton/useCopy built on it; this fails on any other use of navigator.clipboard.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const root = new URL("../src/", import.meta.url).pathname;
const allowed = new Set(["lib/clipboard.ts"]);
const found = [];
const walk = (dir) => {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) { walk(path); continue; }
    if (!/\.(ts|tsx|js|jsx|mjs)$/.test(name)) continue;
    const file = relative(root, path);
    if (allowed.has(file)) continue;
    readFileSync(path, "utf8").split("\n").forEach((line, i) => {
      const code = line.trim();
      if (code.startsWith("//") || code.startsWith("*") || code.startsWith("/*")) return; // comments may name it
      if (/navigator\s*(\?\.|\.)\s*clipboard|["']clipboard["']\s*in\s+navigator/.test(line)) found.push(`src/${file}:${i + 1}: ${line.trim()}`);
    });
  }
};
walk(root);
if (found.length) {
  console.error("navigator.clipboard outside src/lib/clipboard.ts - use copyText or CopyButton (plain HTTP has no navigator.clipboard):");
  for (const line of found) console.error(`  ${line}`);
  process.exit(1);
}
console.log("Clipboard check passed: navigator.clipboard only in src/lib/clipboard.ts");
