#!/usr/bin/env node
/**
 * Check that no plain dropdown lists groups. A fleet can have hundreds of groups, and a native
 * <select> or the Radix <Select> shows them as one long, unsearchable list without their place in
 * the tree. Group choices use SearchSelect with groupOptions() from src/components/search-select.tsx
 * (type to narrow, the group's path as label) - see docs/UI-STYLE.md.
 *
 * Flags every <select>…</select> and <Select>…</Select> in src/**\/*.tsx whose body maps a list
 * named like `groups` (groups.map, allGroups.filter(…).map, …). A dropdown that must stay (a short,
 * fixed list) can carry a `group-picker-ignore` comment inside it.
 *
 *   npm run check:group-pickers
 */
import { readFileSync, readdirSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const srcDir = join(root, "src");

const DROPDOWN = /<(select|Select)\b[\s\S]*?<\/\1>/g;
// a list of groups (`groups`, `allGroups`; not a constant like EVENT_TYPE_GROUPS) mapped into options,
// also after filter/sort/slice in the same expression ([...groups].sort(…).map)
const LISTS_GROUPS = /\b(?:groups|[a-z]\w*Groups)\]?\??\.(?:(?:filter|sort|toSorted|slice)\([^\n]*?\)\??\.)*(?:map|flatMap)\s*\(/;

/** The dropdowns in `source` that list groups: [{ line, text }] */
export function groupDropdowns(source) {
  const found = [];
  for (const match of source.matchAll(DROPDOWN)) {
    const block = match[0];
    if (!LISTS_GROUPS.test(block) || block.includes("group-picker-ignore")) continue;
    found.push({ line: source.slice(0, match.index).split("\n").length, text: block.split("\n")[0].trim() });
  }
  return found;
}

// The detector itself, so a regex change cannot silently turn the check off
const SELF_TEST = [
  [`<select value={x}><option value="">-</option>{groups.map(g => <option key={g.id}>{g.name}</option>)}</select>`, 1],
  [`<Select value={x}>\n<SelectContent>\n{groups.map((g) => (\n<SelectItem key={g.id} value={g.id}>{g.name}</SelectItem>))}\n</SelectContent>\n</Select>`, 1],
  [`<select>{allGroups.filter((g) => !g.is_dynamic).map((g) => <option key={g.id}>{g.name}</option>)}</select>`, 1],
  [`<select>{groups?.map((g) => <option key={g.id}>{g.name}</option>)}</select>`, 1],
  [`<select>{[...groups].sort((a, b) => a.name.localeCompare(b.name)).map((g) => <option key={g.id}>{g.name}</option>)}</select>`, 1],
  [`<select>{groups.length > 0 && kinds.map((k) => <option key={k}>{k}</option>)}</select>`, 0],
  [`<select>{EVENT_TYPE_GROUPS.filter((g) => g.on).map((g) => <optgroup key={g.source} label={g.source} />)}</select>`, 0],
  [`<Select value={groupBy}><SelectContent><SelectItem value="group">By group</SelectItem></SelectContent></Select>`, 0],
  [`<select>{rings.map((r) => <option key={r.id} disabled={!r.node_group_id}>{r.name}</option>)}</select>`, 0],
  [`<select>{/* group-picker-ignore: two fixed groups */}{fixedGroups.map((g) => <option key={g}>{g}</option>)}</select>`, 0],
  [`<SearchSelect options={groupOptions(groups)} value={id} onChange={setId} />`, 0],
];
const selfTestErrors = SELF_TEST.flatMap(([source, expected], i) => {
  const got = groupDropdowns(source).length;
  return got === expected ? [] : [`self-test ${i + 1}: expected ${expected} hit(s), got ${got}`];
});

function tsxFiles(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === "node_modules" ? [] : tsxFiles(path);
    return entry.name.endsWith(".tsx") ? [path] : [];
  });
}

const errors = [...selfTestErrors];
let files = 0;
for (const file of tsxFiles(srcDir)) {
  files++;
  for (const { line, text } of groupDropdowns(readFileSync(file, "utf8"))) {
    errors.push(`${relative(root, file).replaceAll("\\", "/")}:${line}: a dropdown lists groups (${text}) - use SearchSelect with groupOptions()`);
  }
}

if (errors.length) {
  console.error(errors.join("\n"));
  process.exitCode = 1;
} else {
  console.log(`Group pickers checked: no plain group dropdown in ${files} files`);
}
