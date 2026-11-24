import { postAdminAssignment, uiRoute } from "@/lib/ui-api";

export const POST = uiRoute({ name: "admin-assignment", method: "POST", capability: "manage_users", screen: "settings" }, postAdminAssignment);
