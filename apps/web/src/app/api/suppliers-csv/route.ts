import { NextResponse, type NextRequest } from "next/server";

import { agentConfig } from "@/lib/api/config";
import { userHeader } from "@/lib/api/user-header";
import { resolveAsOf, todayInRome } from "@/lib/asof";
import { getLocale } from "@/lib/i18n/server";
import { can } from "@/lib/roles";
import { getApiUser } from "@/lib/session";

/** Supplier KPIs as CSV for the signed-in user (supplier IDs only, no names), in the UI language. */
export async function GET(request: NextRequest) {
  const user = await getApiUser();
  if (!user) return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  if (!can(user, "export")) return NextResponse.json({ error: "forbidden" }, { status: 403 });
  const asOf = resolveAsOf(request.nextUrl.searchParams.get("as_of"), todayInRome());
  const { baseUrl, token } = agentConfig();
  const lang = await getLocale();
  const upstream = await fetch(`${baseUrl}/suppliers.csv?as_of=${encodeURIComponent(asOf)}&lang=${lang}`, {
    headers: { "X-Internal-Token": token, ...(await userHeader()) },
    cache: "no-store",
    signal: AbortSignal.timeout(15_000),
  });
  if (!upstream.ok) return NextResponse.json({ error: "export failed" }, { status: 502 });
  return new NextResponse(await upstream.arrayBuffer(), {
    headers: {
      "Content-Type": "text/csv; charset=utf-8",
      "Content-Disposition": upstream.headers.get("content-disposition") ?? `attachment; filename="supplier-kpis-${asOf}.csv"`,
      "Cache-Control": "no-store",
    },
  });
}
