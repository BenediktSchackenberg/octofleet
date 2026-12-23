#!/usr/bin/env node
// Guard: German declension of "Agent" in src/locales/de.json (docs/UI-STYLE.md, Texts): der Agent, die Agenten,
// des Agenten, dem/den Agenten - never the English plural "Agents" ("die Agents", "des Agents") and never "den Agent" /
// "dem Agent" / "einen neueren Agent". Compounds keep the stem ("Agent-Version", "Linux-Agent"). Only the values are
// checked: keys are English (checkAgents).
import { readFileSync } from "node:fs";

const file = new URL("../src/locales/de.json", import.meta.url).pathname;
const rules = [
  [/\bAgents\b/, '"Agents" -> "Agenten" (des Agenten, die Agenten)'],
  [/\b(?:[Dd]em|[Dd]en|[Ee]inem|[Ee]inen|[Dd]iesem|[Dd]iesen|[Jj]edem|[Jj]eden|[Kk]einem|[Kk]einen|[Ii]hrem|[Ii]hren|[Ss]einem|[Ss]einen|[Vv]om|[Zz]um|[Bb]eim)(?: [a-zäöüß]+e[nm])? (?:[A-Za-z0-9]+-)?Agent\b(?!-)/,
   '"den/dem Agent" -> "den/dem Agenten"'],
];
const found = [];
const walk = (node, path) => {
  if (typeof node === "string") {
    for (const [re, fix] of rules) {
      const m = node.match(re);
      if (m) found.push(`${path}: ${fix}: ...${node.slice(Math.max(0, m.index - 30), m.index + m[0].length + 30)}...`);
    }
  } else if (node && typeof node === "object") {
    for (const [k, v] of Object.entries(node)) walk(v, path ? `${path}.${k}` : k);
  }
};
walk(JSON.parse(readFileSync(file, "utf8")), "");
if (found.length) {
  console.error(`German terms in src/locales/de.json (docs/UI-STYLE.md, Texts) - ${found.length} to fix:`);
  for (const line of found) console.error(`  ${line}`);
  process.exit(1);
}
console.log("German terms check passed: der Agent, die Agenten, des Agenten, den Agenten");
