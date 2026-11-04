import { NextResponse, type NextRequest } from "next/server";

import { api } from "@/lib/api/client";
import { resolveAsOf, todayInRome } from "@/lib/asof";
import { getApiUser } from "@/lib/session";

const MAX_QUERY = 100;

export async function GET(request: NextRequest) {
  if (!(await getApiUser())) return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  const q = (request.nextUrl.searchParams.get("q") ?? "").trim().slice(0, MAX_QUERY);
  if (q.length < 2) return NextResponse.json({ lines: [], suppliers: [], items: [] });
  const asOf = resolveAsOf(request.nextUrl.searchParams.get("as_of"), todayInRome());
  return NextResponse.json(await api.search(asOf, q));
}
