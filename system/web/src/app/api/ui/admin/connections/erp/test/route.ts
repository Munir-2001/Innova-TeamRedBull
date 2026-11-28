import { postErpTest, uiRoute } from "@/lib/ui-api";

export const POST = uiRoute({ name: "admin-erp-test", method: "POST", capability: "manage_users", screen: "settings" }, postErpTest);
