import { postErp, uiRoute } from "@/lib/ui-api";

export const POST = uiRoute({ name: "admin-erp-save", method: "POST", capability: "manage_users", screen: "settings" }, postErp);
