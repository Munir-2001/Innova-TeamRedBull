import { NextResponse, type NextRequest } from "next/server";

import { agentConfig } from "@/lib/api/client";
import { todayInRome } from "@/lib/asof";
import { agentExportPath, parseExportQuery } from "@/lib/exports";
import { getLocale } from "@/lib/i18n/server";
import { getApiUser } from "@/lib/session";

/**
 * CSV / PDF export of the Today list or the decision log for the signed-in user, in the UI
 * language: the agent builds the file (internal token added here, server-side), we stream it back.
 */
export async function GET(request: NextRequest, { params }: RouteContext<"/api/exports/[kind]">) {
  if (!(await getApiUser())) return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  const { kind } = await params;
  const query = parseExportQuery(kind, request.nextUrl.searchParams, todayInRome());
  if (!query) return NextResponse.json({ error: "bad export request" }, { status: 400 });
  const { baseUrl, token } = agentConfig();
  const upstream = await fetch(`${baseUrl}${agentExportPath(query, await getLocale())}`, {
    headers: { "X-Internal-Token": token },
    cache: "no-store",
    signal: AbortSignal.timeout(30_000),
  });
  if (!upstream.ok || !upstream.body) return NextResponse.json({ error: "export failed" }, { status: 502 });
  return new NextResponse(upstream.body, {
    headers: {
      "Content-Type": upstream.headers.get("content-type") ?? "application/octet-stream",
      "Content-Disposition": upstream.headers.get("content-disposition") ?? "attachment",
      "Cache-Control": "no-store",
    },
  });
}
