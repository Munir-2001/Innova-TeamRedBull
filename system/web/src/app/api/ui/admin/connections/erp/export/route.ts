import { postErpExport, uiRoute } from "@/lib/ui-api";

export const POST = uiRoute({ name: "admin-erp-export", method: "POST", capability: "manage_users", screen: "settings" }, postErpExport);
