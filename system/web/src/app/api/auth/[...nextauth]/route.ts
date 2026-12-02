import type { NextRequest } from "next/server";

import { handlers } from "@/auth";
import { publicRequest } from "@/lib/auth-public-url";

export const GET = (req: NextRequest) => handlers.GET(publicRequest(req));
export const POST = (req: NextRequest) => handlers.POST(publicRequest(req));
