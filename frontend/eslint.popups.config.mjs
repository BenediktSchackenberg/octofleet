// Only the rule against native popups, for CI: the full config (eslint.config.mjs) still has older findings of other
// rules on main, so CI runs this one on every file. The Next configs are loaded with all their rules off, so their
// plugins (and the files' eslint-disable comments for them) stay known.
import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";
import { noNativePopups } from "./eslint.popups.mjs";

const rulesOff = (configs) => configs.map((config) => config.rules
  ? { ...config, rules: Object.fromEntries(Object.keys(config.rules).map((rule) => [rule, "off"])) } : config);

export default defineConfig([
  ...rulesOff(nextVitals),
  ...rulesOff(nextTs),
  globalIgnores([".next/**", "out/**", "build/**", "next-env.d.ts", "test-results/**"]),
  { linterOptions: { reportUnusedDisableDirectives: "off" }, rules: noNativePopups },
]);
