import { NextResponse, type NextRequest } from "next/server";

import { api, NotFoundError } from "@/lib/api/client";
import { resolveAsOf, todayInRome } from "@/lib/asof";
import { getApiUser } from "@/lib/session";

/** One PO line for the detail sheet, so opening it never re-runs the list query. */
export async function GET(request: NextRequest, { params }: RouteContext<"/api/lines/[key]">) {
  if (!(await getApiUser())) return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  const { key } = await params;
  if (!/^[\w.-]{1,40}$/.test(key)) return NextResponse.json({ error: "bad key" }, { status: 400 });
  const asOf = resolveAsOf(request.nextUrl.searchParams.get("as_of"), todayInRome());
  try {
    return NextResponse.json(await api.line(asOf, key), { headers: { "Cache-Control": "no-store" } });
  } catch (error) {
    if (error instanceof NotFoundError) return NextResponse.json({ error: "not found" }, { status: 404 });
    throw error;
  }
}
