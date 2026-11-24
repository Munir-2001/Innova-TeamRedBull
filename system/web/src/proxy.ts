import { NextResponse } from "next/server";

import { auth } from "@/auth";
import { HOME, decideAccess, retiredTarget } from "@/lib/access";
import { isRole } from "@/lib/roles";

/**
 * First line of access control: the retired screens' paths go to their /ui equivalents, every
 * other path needs a session (pages re-check with requireUser, route handlers with getApiUser).
 */
export const proxy = auth((request) => {
  const user = request.auth?.user;
  const role = user && isRole(user.role) ? user.role : null;
  const { pathname, search } = request.nextUrl;
  const retired = retiredTarget(pathname, request.nextUrl.searchParams);
  if (retired) return NextResponse.redirect(new URL(retired, request.nextUrl));
  switch (decideAccess(pathname, role)) {
    case "login": {
      const url = new URL("/login", request.nextUrl);
      url.searchParams.set("callbackUrl", `${pathname}${search}`);
      return NextResponse.redirect(url);
    }
    case "home":
      return NextResponse.redirect(new URL(HOME, request.nextUrl));
    case "forbidden":
      return NextResponse.redirect(new URL("/forbidden", request.nextUrl));
    case "unauthorized":
      return NextResponse.json({ error: "unauthorized" }, { status: 401 });
    case "allow":
      return NextResponse.next();
  }
});

// /api/ui/sign-out is left out: the proxy's auth() wrapper re-issues the session cookie on every
// response it sees, and on sign-out that refreshed cookie could land after the handler's deletion
// and keep the session alive. The handler checks the session, Origin and content type itself
// (`uiRoute`), so nothing is reachable without a session.
export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico|api/ui/sign-out$|.*\\.(?:png|svg|ico|webp|woff2)$).*)"],
};
