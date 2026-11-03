import { NextResponse, type NextRequest } from "next/server";

import { api } from "@/lib/api/client";
import { resolveAsOf, todayInRome } from "@/lib/asof";
import { getApiUser } from "@/lib/session";

/** Sidebar badges for a replay date (the layout's own counts go stale on navigation). */
export async function GET(request: NextRequest) {
  if (!(await getApiUser())) return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  const asOf = resolveAsOf(request.nextUrl.searchParams.get("as_of"), todayInRome());
  const { followups, inbox } = await api.counts(asOf);
  return NextResponse.json({ followups, inbox });
}
