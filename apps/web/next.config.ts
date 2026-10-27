import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Every view is per-user and per-as_of, so pages render at request time.
  // Cache Components stays off until a screen benefits from it (docs/decisions.md).
  output: "standalone",
  poweredByHeader: false,
  devIndicators: false,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
