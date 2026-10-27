import { NextResponse, type NextRequest } from "next/server";

import { api, NotFoundError } from "@/lib/api/client";
import { resolveAsOf, todayInRome } from "@/lib/asof";
import { getApiUser } from "@/lib/session";

/** Email text, only for the expand in the PO line timeline (never logged). */
export async function GET(request: NextRequest, { params }: RouteContext<"/api/emails/[id]">) {
  if (!(await getApiUser())) return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  const { id } = await params;
  if (!/^\d{1,12}$/.test(id)) return NextResponse.json({ error: "bad id" }, { status: 400 });
  const asOf = resolveAsOf(request.nextUrl.searchParams.get("as_of"), todayInRome());
  try {
    return NextResponse.json(await api.email(asOf, Number(id)), { headers: { "Cache-Control": "no-store" } });
  } catch (error) {
    if (error instanceof NotFoundError) return NextResponse.json({ error: "not found" }, { status: 404 });
    throw error;
  }
}
