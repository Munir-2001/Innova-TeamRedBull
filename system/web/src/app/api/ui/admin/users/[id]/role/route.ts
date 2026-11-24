import { postAdminRole, uiRoute } from "@/lib/ui-api";

export const POST = uiRoute({ name: "admin-role", method: "POST", capability: "manage_users", screen: "settings" }, postAdminRole);
