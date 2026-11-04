import { NextResponse } from "next/server";

import { auth } from "@/auth";
import { decideAccess } from "@/lib/access";
import { AS_OF_HEADER, PATH_HEADER } from "@/lib/request-context";
import { isRole } from "@/lib/roles";

/**
 * First line of access control (pages re-check with requireAccess) and request context:
 * layouts cannot read search params, so as_of is forwarded as a request header.
 */
export const proxy = auth((request) => {
  const user = request.auth?.user;
  const role = user && isRole(user.role) ? user.role : null;
  const { pathname, search } = request.nextUrl;
  switch (decideAccess(pathname, role)) {
    case "login": {
      const url = new URL("/login", request.nextUrl);
      url.searchParams.set("callbackUrl", `${pathname}${search}`);
      return NextResponse.redirect(url);
    }
    case "home":
      return NextResponse.redirect(new URL("/", request.nextUrl));
    case "forbidden":
      return NextResponse.redirect(new URL("/forbidden", request.nextUrl));
    case "unauthorized":
      return NextResponse.json({ error: "unauthorized" }, { status: 401 });
    case "allow": {
      const headers = new Headers(request.headers);
      headers.set(AS_OF_HEADER, request.nextUrl.searchParams.get("as_of") ?? "");
      headers.set(PATH_HEADER, pathname);
      return NextResponse.next({ request: { headers } });
    }
  }
});

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico|.*\\.(?:png|svg|ico|webp|woff2)$).*)"],
};
