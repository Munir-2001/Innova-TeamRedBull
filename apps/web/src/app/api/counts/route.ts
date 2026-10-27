import { NextResponse, type NextRequest } from "next/server";

import { api } from "@/lib/api/client";
import { resolveAsOf, todayInRome } from "@/lib/asof";
import { getApiUser } from "@/lib/session";

/** Sidebar badges for a replay date (the layout's own counts go stale on navigation). */
export async function GET(request: NextRequest) {
  if (!(await getApiUser())) return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  const asOf = resolveAsOf(request.nextUrl.searchParams.get("as_of"), todayInRome());
  const today = await api.today(asOf);
  return NextResponse.json({ followups: today.kpis.to_approve.value, inbox: today.kpis.waiting_on_us.value });
}
