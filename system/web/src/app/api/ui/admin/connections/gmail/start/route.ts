import { postGmailStart, uiRoute } from "@/lib/ui-api";

export const POST = uiRoute({ name: "admin-gmail-start", method: "POST", capability: "manage_users", screen: "settings" }, postGmailStart);
