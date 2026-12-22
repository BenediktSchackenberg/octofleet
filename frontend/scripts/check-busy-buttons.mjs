#!/usr/bin/env node
/**
 * Check that every button that calls the server shows that it works: a spinner, disabled while the call runs,
 * aria-busy (docs/UI-STYLE.md, "Actions that call the server"). A button whose click "does nothing" for seconds
 * (Scan now, Refresh, Test) is clicked again, or the user does not know whether anything happened.
 *
 * Flags every <Button> and <button> in src/**\/*.tsx whose onClick starts work that returns a promise and that does
 * not show it:
 *   - onClick={() => void save()}, onClick={async () => …}, onClick={() => apiClient.post(…)}, fetch(…)
 *   - onClick={reload}, onClick={triggerScan}, onClick={() => retryRun(id)}: a handler named for a server action
 *     (load, refresh, fetch, scan, sync, test, retry, save, delete, ... - VERBS below, also as handleSave)
 * Such a button is a BusyButton or RefreshButton (src/components/ui/busy-button.tsx), or carries aria-busy itself
 * (useBusy() for a hand-made button). Calls that return at once are not flagged: copyText, router.*, set*.
 *
 * Buttons not moved yet are listed in busy-allowlist.json by file, with the number left in it and the reason;
 * the check fails when a file has more than its allowance (a new button without the mechanism) and reminds to
 * lower an allowance that is too high (a button was moved).
 *
 *   npm run check:busy            check
 *   node scripts/check-busy-buttons.mjs --list   print every flagged button (file:line)
 */
import { readFileSync, readdirSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const srcDir = join(root, "src");
const allowlistPath = join(root, "busy-allowlist.json");

// the opening tag of a button, up to its first unnested ">" (attribute values hold arrow functions with "=>")
function openingTags(source) {
  const tags = [];
  const start = /<(Button|button)\b/g;
  for (const match of source.matchAll(start)) {
    let depth = 0, i = match.index + match[0].length;
    for (; i < source.length; i++) {
      const c = source[i];
      if (c === "{") depth++;
      else if (c === "}") depth--;
      else if (c === ">" && depth === 0 && source[i - 1] !== "=") break;
    }
    tags.push({ index: match.index, text: source.slice(match.index, i + 1) });
  }
  return tags;
}

/** The handler of the tag's onClick, or null */
function onClickOf(tag) {
  const at = tag.indexOf("onClick={");
  if (at < 0) return null;
  let depth = 0, i = at + "onClick=".length;
  for (let j = i; j < tag.length; j++) {
    if (tag[j] === "{") depth++;
    else if (tag[j] === "}" && --depth === 0) return tag.slice(i + 1, j).trim();
  }
  return null;
}

const SYNC_CALLS = /^(?:update$|copyText|copy|router\.|navigator\.|window\.|set[A-Z]|toast\.)/;
// a name that says it asks the server: reload, refreshAll, fetchData, scanIsos, testRule, retryRun, handleSyncFromMicrosoft
const VERBS = "(?:re)?load|refresh|fetch|scan|sync|test|retry|trigger|start|download|run|reconcile|evaluate|deploy|submit|save|approve|reject|install|remove|delete|update|create|import|export|cancel|resume|request|send|provision|ignore|restore|forget|revoke|dismiss|promote|mount|apply|put|post|patch";
const LOWER_ACTION = new RegExp(`^(?:handle(?:${VERBS})|(?:${VERBS}))(?:[A-Z]\\w*)?$`);

/** Does this handler start work that returns a promise? */
export function callsServer(handler) {
  if (!handler) return false;
  if (/^[\w.]+$/.test(handler)) return LOWER_ACTION.test(handler.split(".").pop());
  if (/^async\b/.test(handler)) return true;
  if (/\bapiClient\.|\bfetch\(/.test(handler)) return true;
  for (const [, name] of handler.matchAll(/\bvoid\s+([\w.]+)\s*\(/g)) if (!SYNC_CALLS.test(name)) return true;
  // a call of an action by name, with or without void: () => retryRun(id), () => { setOpen(true); loadSnapshots(); }
  for (const [, name] of handler.matchAll(/(?:^|[;{>]\s*)([\w.]+)\s*\(/g)) {
    if (!SYNC_CALLS.test(name) && LOWER_ACTION.test(name.split(".").pop())) return true;
  }
  return false;
}

/** The buttons in `source` that call the server without showing it: [{ line, text }] */
export function silentButtons(source) {
  return openingTags(source).flatMap(({ index, text }) => {
    if (/\baria-busy=/.test(text) || !callsServer(onClickOf(text))) return [];
    return [{ line: source.slice(0, index).split("\n").length, text: text.replace(/\s+/g, " ").slice(0, 120) }];
  });
}

// The detector itself, so a regex change cannot silently turn the check off
const SELF_TEST = [
  [`<Button size="sm" onClick={() => void reload()}>Refresh</Button>`, 1],
  [`<Button onClick={reload}>Refresh</Button>`, 1],
  [`<Button onClick={() => loadMore()}>More</Button>`, 1],
  [`<button type="button" onClick={async () => { await apiClient.post("/x", {}); }}>Go</button>`, 1],
  [`<Button onClick={() => apiClient.post("/x", {})}>Go</Button>`, 1],
  [`<Button size="sm" variant="outline" onClick={() => void test(account)}>Test</Button>`, 1],
  [`<Button onClick={(e) => { e.stopPropagation(); void scan(row); }}>Scan</Button>`, 1],
  [`<Button onClick={() => void copyText(text)}>Copy</Button>`, 0],
  [`<Button onClick={() => setOpen(true)}>Open</Button>`, 0],
  [`<Button onClick={triggerScan}>Scan</Button>`, 1],
  [`<Button onClick={(e) => { e.stopPropagation(); retryRun(run.id); }}>Retry</Button>`, 1],
  [`<Button onClick={() => { setShowPromote(true); loadSnapshots(); }}>Promote</Button>`, 1],
  [`<Button onClick={handleOpen}>Open</Button>`, 0],
  [`<Button onClick={onClose}>Close</Button>`, 0],
  [`<Button onClick={() => updateStatus(x.id, "resolved")}>Resolve</Button>`, 1],
  [`<Button onClick={() => runningCount()}>x</Button>`, 0],
  [`<Button onClick={() => router.push("/x")}>Go</Button>`, 0],
  [`<button aria-busy={busy} disabled={busy} onClick={() => void run(save)}>Save</button>`, 0],
  [`<BusyButton onAction={reload}>Refresh</BusyButton>`, 0],
  [`<RefreshButton onRefresh={reload} />`, 0],
  [`<Button disabled={x => x > 1} onClick={() => void save()}>Save</Button>`, 1],
];
const selfTestErrors = SELF_TEST.flatMap(([source, expected], i) => {
  const got = silentButtons(source).length;
  return got === expected ? [] : [`self-test ${i + 1}: expected ${expected} hit(s), got ${got}`];
});

function tsxFiles(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === "node_modules" ? [] : tsxFiles(path);
    return entry.name.endsWith(".tsx") ? [path] : [];
  });
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) main();

function main() {
  const allowlist = JSON.parse(readFileSync(allowlistPath, "utf8")).files;
  const list = process.argv.includes("--list");
  const errors = [...selfTestErrors];
  const notes = [];
  let files = 0, found = 0;
  const seen = new Set();
  for (const file of tsxFiles(srcDir)) {
    files++;
    const name = relative(root, file).replaceAll("\\", "/");
    const hits = silentButtons(readFileSync(file, "utf8"));
    found += hits.length;
    if (list) for (const { line, text } of hits) console.log(`${name}:${line}: ${text}`);
    const allowed = allowlist[name];
    if (allowed) seen.add(name);
    const limit = allowed?.count ?? 0;
    if (hits.length > limit) {
      for (const { line, text } of hits) {
        errors.push(`${name}:${line}: a button calls the server without showing it (${text}) - use BusyButton or RefreshButton (components/ui/busy-button.tsx)`);
      }
      if (allowed) errors.push(`${name}: ${hits.length} such buttons, the allowlist allows ${limit}`);
    } else if (hits.length < limit) {
      notes.push(`${name}: ${hits.length} left, the allowlist still allows ${limit} - lower it in busy-allowlist.json`);
    }
  }
  for (const name of Object.keys(allowlist)) {
    if (!seen.has(name)) notes.push(`${name}: in busy-allowlist.json but not found - remove it`);
  }
  for (const [name, entry] of Object.entries(allowlist)) {
    if (!entry.reason?.trim()) errors.push(`${name}: busy-allowlist.json needs a reason`);
  }

  if (notes.length) console.log(notes.join("\n"));
  if (errors.length) {
    console.error(errors.join("\n"));
    process.exitCode = 1;
  } else {
    console.log(`Busy buttons checked: ${files} files, ${found} buttons left on the allowlist`);
  }
}
