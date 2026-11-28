import { postGmail, uiRoute } from "@/lib/ui-api";

export const POST = uiRoute({ name: "admin-gmail-save", method: "POST", capability: "manage_users", screen: "settings" }, postGmail);
