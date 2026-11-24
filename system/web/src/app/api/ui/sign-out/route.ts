import { postSignOut, uiRoute } from "@/lib/ui-api";

export const POST = uiRoute({ name: "sign-out", method: "POST" }, postSignOut);
