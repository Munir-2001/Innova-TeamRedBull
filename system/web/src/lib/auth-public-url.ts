import { NextRequest } from "next/server";

/**
 * The request as the browser addressed it. The standalone server sees its own listen address in
 * `req.url` (0.0.0.0:3000 in Docker, 127.0.0.1:3000 behind IIS) and Auth.js builds the Google
 * `redirect_uri` of the token exchange and its own redirects from it, so Google refused the
 * sign-in and the browser was sent to the listen address. Rebuilt from X-Forwarded-Host / Host
 * (IIS sets both; AUTH_TRUST_HOST already trusts them). AUTH_URL, when set, wins as before.
 */
export function publicRequest(req: NextRequest): NextRequest {
  if (process.env.AUTH_URL || process.env.NEXTAUTH_URL) return req;
  const host = req.headers.get("x-forwarded-host") ?? req.headers.get("host");
  if (!host) return req;
  const proto =
    req.headers.get("x-forwarded-proto") ?? req.nextUrl.protocol.replace(/:$/, "");
  if (proto !== "http" && proto !== "https") return req;
  const url = new URL(`${req.nextUrl.pathname}${req.nextUrl.search}`, `${proto}://${host}`);
  if (url.origin === req.nextUrl.origin) return req;
  // the fields one by one: passing the request itself as the init drops its method (a POST
  // became a GET)
  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  return new NextRequest(url, {
    method: req.method,
    headers: req.headers,
    body: hasBody ? req.body : undefined,
    ...(hasBody ? { duplex: "half" } : {}),
  } as ConstructorParameters<typeof NextRequest>[1]);
}
