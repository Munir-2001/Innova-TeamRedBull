import path from "node:path";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "src"),
      "server-only": path.resolve(import.meta.dirname, "tests/unit/server-only-stub.ts"),
    },
  },
  test: {
    environment: "jsdom",
    include: ["tests/unit/**/*.test.{ts,tsx}"],
    setupFiles: ["tests/unit/setup.ts"],
    coverage: {
      provider: "v8",
      include: [
        "src/lib/**",
        "src/components/data/{state,risk-bar,rel-date,gap-badge,rate-bar,empty-state,page-intro}.tsx",
        "src/components/line-detail/promise-chart.tsx",
      ],
      // server-only modules (session, request context, API client) are covered by Playwright
      exclude: ["src/lib/session.ts", "src/lib/utils.ts", "src/lib/request-context.ts", "src/lib/api/client.ts", "src/lib/api/cached.ts", "src/lib/api/user-header.ts"],
      thresholds: { lines: 80, functions: 80, branches: 80, statements: 80 },
    },
  },
});
