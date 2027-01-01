/** C7-1: a cluster run's texts in the reader's language.
 *
 *  The agent and the server keep each text as it always was - its English, shown when nothing better is known (old runs,
 *  an agent of round 6) - and next to it as a node: a string (a name or a value, shown as it is), {c: code, a: {name:
 *  node}} or {j: separator, i: [node]}. The templates are the locales' "runText" (en equal to the code's own, a test
 *  compares them); a plural text has the forms "one" and "other", chosen by its parameter "count".
 *
 *  The rule: a translation is shown only when the English template with these parameters gives exactly the stored
 *  English - a code that does not match its text (or a template missing) is never shown, the English is. */
import de from "@/locales/de.json";
import en from "@/locales/en.json";
import es from "@/locales/es.json";

export type RunTextNode = string | { c: string; a?: Record<string, RunTextNode> } | { j: string; i: RunTextNode[] };
/** the "t" object of a stored item: its coded texts by field (details: one node per line) */
export type RunTexts = Record<string, RunTextNode | RunTextNode[] | null | undefined> | null | undefined;
type Template = string | { one: string; other: string };
type Templates = Record<string, Template>;
export type RunTextLocale = "en" | "de" | "es";

const TEMPLATES: Record<RunTextLocale, Templates> = {
  en: (en as unknown as { runText: Templates }).runText,
  de: (de as unknown as { runText: Templates }).runText,
  es: (es as unknown as { runText: Templates }).runText,
};
const STEPS: Record<RunTextLocale, Record<string, string>> = {
  en: (en as unknown as { clusterRuns: { step: Record<string, string> } }).clusterRuns.step,
  de: (de as unknown as { clusterRuns: { step: Record<string, string> } }).clusterRuns.step,
  es: (es as unknown as { clusterRuns: { step: Record<string, string> } }).clusterRuns.step,
};
const NUMBER_LOCALE: Record<RunTextLocale, string> = { en: "en-US", de: "de-DE", es: "es-ES" };
const PLACEHOLDER = /\{([A-Za-z][A-Za-z0-9]*)\}/g;

class Missing extends Error {}

/** A node with the templates of one language (`english`: the code's own templates - a step is its id). Throws Missing
 *  for a code or a parameter that is not there. One pass: a value that contains "{x}" is never filled again. */
export function renderNode(node: RunTextNode, locale: RunTextLocale, english = locale === "en"): string {
  if (typeof node === "string") return node;
  if ("j" in node) return node.i.map((i) => renderNode(i, locale, english)).join(node.j);
  const args = node.a ?? {};
  if (node.c === "num.gb") {
    // C8-2: a size in GB with one decimal in the reader's number format ("72.0 GB", "72,0 GB"); English as the server
    // wrote it ("1,024.0 GB")
    const value = Number(typeof args.value === "string" ? args.value : NaN);
    if (!Number.isFinite(value)) throw new Missing(node.c);
    return `${new Intl.NumberFormat(english ? "en-US" : NUMBER_LOCALE[locale], { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(value)} GB`;
  }
  if (node.c.startsWith("step.")) {
    const id = node.c.slice(5);
    return english ? id : STEPS[locale][id] ?? id;
  }
  const template = TEMPLATES[english ? "en" : locale][node.c];
  if (template === undefined) throw new Missing(node.c);
  const text = typeof template === "string" ? template : args.count === "1" ? template.one : template.other;
  return text.replace(PLACEHOLDER, (_, name: string) => {
    const value = args[name];
    if (value === undefined) throw new Missing(`${node.c}.${name}`);
    return renderNode(value, locale, english);
  });
}

/** The text to show: the translation when the node renders back to the stored English, else the English */
export function runText(locale: RunTextLocale, text: string | null | undefined, node: RunTextNode | null | undefined): string {
  const stored = text ?? "";
  if (!node || locale === "en") return stored;
  try {
    if (renderNode(node, "en", true) !== stored) return stored;
    return renderNode(node, locale);
  } catch (e) {
    if (e instanceof Missing) return stored;
    throw e;
  }
}

/** An item's field ("action", "reason", ...) in the reader's language */
export function fieldText(locale: RunTextLocale, item: { t?: RunTexts }, field: string): string {
  const node = item.t?.[field];
  const value = (item as Record<string, unknown>)[field];
  return runText(locale, typeof value === "string" ? value : null, Array.isArray(node) ? null : node);
}

/** fieldText for a place people read first: in English, too, a step is its name ("Restart"), not its id ("restart") */
export function namedFieldText(locale: RunTextLocale, item: { t?: RunTexts }, field: string): string {
  const text = fieldText(locale, item, field);
  const node = item.t?.[field];
  if (locale !== "en" || !node || Array.isArray(node)) return text;
  try {
    return renderNode(node, "en", true) === text ? renderNode(node, "en", false) : text;
  } catch (e) {
    if (e instanceof Missing) return text;
    throw e;
  }
}

/** A list field (details) line by line */
export function listText(locale: RunTextLocale, lines: string[] | null | undefined, nodes: RunTextNode[] | null | undefined | unknown): string[] {
  const coded = Array.isArray(nodes) ? (nodes as RunTextNode[]) : [];
  return (lines ?? []).map((line, i) => runText(locale, line, coded[i] ?? null));
}

/** A capacity value "<node>: <text>" without its node's name (the plan's column is the node's row) */
export function capacityText(locale: RunTextLocale, name: string, value: string, node: RunTextNode | null | undefined): string {
  if (node && typeof node === "object" && "c" in node && node.c === "cap.node" && node.a?.node === name && node.a.text !== undefined
      && value.startsWith(`${name}: `)) {
    return runText(locale, value.slice(name.length + 2), node.a.text);
  }
  const text = runText(locale, value, node);
  return text.startsWith(`${name}: `) ? text.slice(name.length + 2) : text;
}

const STOP_ACTIONS: Record<string, string> = { "turn off": "vm.stop.2", save: "vm.stop.3", "shut down": "vm.stop.4", unknown: "vm.stop.unknown" };

/** A VM's stop action by the name the agent sends ("save") in the reader's language (the agent's codes vm.stop.*) */
export function stopActionText(locale: RunTextLocale, name: string | null | undefined): string {
  const code = STOP_ACTIONS[name ?? "unknown"];
  return code ? runText(locale, name ?? "unknown", { c: code, a: {} }) : (name ?? "-");
}
