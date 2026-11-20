import { getAdminUsers, uiRoute } from "@/lib/ui-api";

export const GET = uiRoute({ name: "admin-users", capability: "manage_users", screen: "settings" }, getAdminUsers);
