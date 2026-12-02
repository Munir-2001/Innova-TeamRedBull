import type { NextConfig } from "next";

/**
 * Sent on every response. No script-src CSP yet (Next's inline bootstrap would need nonces);
 * these block framing (clickjacking on approve/send), MIME sniffing, and leaking URLs, which
 * carry search terms and replay dates, to other origins.
 */
export const SECURITY_HEADERS = [
  { key: "Content-Security-Policy", value: "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "same-origin" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=()" },
  { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
] as const;

/**
 * The system/ui app (static bundle in public/ui, `make ui-build`) has no inline script, so its
 * pages get a full CSP: scripts, styles and API calls from this origin only. Tailwind and React
 * set inline styles, hence 'unsafe-inline' for styles alone.
 */
export const UI_CSP =
  "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; " +
  "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'";
/**
 * The sign-in page may also hand the browser to Google ("Sign in with Google": the server action
 * redirects there; without JavaScript that is a form POST followed by a redirect, which
 * form-action governs). Only this page, only Google's sign-in host.
 */
export const LOGIN_CSP = SECURITY_HEADERS[0].value.replace("form-action 'self'", "form-action 'self' https://accounts.google.com");
/** The HTML names the hashed bundle files: never cached, so a new build is picked up at once. */
export const UI_HTML_PATHS = ["/ui", "/ui/index.html"] as const;

const nextConfig: NextConfig = {
  async headers() {
    // a later rule wins for the same header key
    return [
      { source: "/:path*", headers: [...SECURITY_HEADERS] },
      { source: "/ui/:path*", headers: [{ key: "Content-Security-Policy", value: UI_CSP }] },
      { source: "/login", headers: [{ key: "Content-Security-Policy", value: LOGIN_CSP }] },
      ...UI_HTML_PATHS.map((source) => ({ source, headers: [{ key: "Cache-Control", value: "no-store" }] })),
    ];
  },
  // the proxy has already required a session for /ui and its files (src/lib/roles.ts)
  async rewrites() {
    return [{ source: "/ui", destination: "/ui/index.html" }];
  },
  // Every view is per-user and per-as_of, so pages render at request time.
  // Cache Components stays off until a screen benefits from it (docs/reference/decisions.md).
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
