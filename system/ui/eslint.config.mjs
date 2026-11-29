import { defineConfig, globalIgnores } from "eslint/config";
import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

// The rules below keep real values out of anything that outlives the page (console, browser
// storage) and secrets out of the bundle (no env var but Vite's own BASE_URL / DEV).
const NO_STORAGE = ["localStorage", "sessionStorage", "indexedDB"].map((name) => ({
  name,
  message: "API data is never kept in the browser (system/ui/README.md).",
}));

export default defineConfig([
  globalIgnores(["node_modules/**", "dist/**"]),
  ...tseslint.configs.recommended,
  reactHooks.configs.flat.recommended,
  {
    files: ["src/**/*.{ts,tsx}"],
    rules: {
      "no-console": "error",
      "no-restricted-globals": ["error", ...NO_STORAGE],
      "no-restricted-properties": [
        "error",
        ...NO_STORAGE.map(({ name, message }) => ({ object: "window", property: name, message })),
      ],
      "no-restricted-syntax": [
        "error",
        {
          selector:
            "MemberExpression[object.type='MemberExpression'][object.object.type='MetaProperty'][object.property.name='env']:not([property.name=/^(BASE_URL|DEV)$/])",
          message: "No env var in the UI bundle: only import.meta.env.BASE_URL and .DEV.",
        },
        {
          selector: "CallExpression[callee.property.name=/^toMatch(Inline)?Snapshot$/]",
          message: "No snapshot tests: assert on roles and counts.",
        },
      ],
    },
  },
  {
    // the viewer's theme, text size and collapsed navigation only (src/api/prefs.ts writes three fixed keys, no API data)
    files: ["src/api/prefs.ts"],
    rules: { "no-restricted-properties": "off" },
  },
  {
    // every network call goes through the one client, which adds as_of handling and error codes
    files: ["src/**/*.{ts,tsx}"],
    ignores: ["src/api/client.ts", "src/**/*.test.{ts,tsx}", "src/test/**"],
    rules: {
      "no-restricted-globals": [
        "error",
        ...NO_STORAGE,
        { name: "fetch", message: "Use src/api/client.ts." },
      ],
    },
  },
]);
