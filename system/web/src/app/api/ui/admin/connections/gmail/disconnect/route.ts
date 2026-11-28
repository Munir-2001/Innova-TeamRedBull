import { postGmailDisconnect, uiRoute } from "@/lib/ui-api";

export const POST = uiRoute({ name: "admin-gmail-disconnect", method: "POST", capability: "manage_users", screen: "settings" }, postGmailDisconnect);
