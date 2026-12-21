import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";
import { noNativePopups } from "./eslint.popups.mjs";

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  // never a native browser popup (eslint.popups.mjs)
  { rules: noNativePopups },
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
  ]),
]);

export default eslintConfig;
