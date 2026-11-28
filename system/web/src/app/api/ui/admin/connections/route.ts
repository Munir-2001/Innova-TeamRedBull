import { getConnections, uiRoute } from "@/lib/ui-api";

export const GET = uiRoute({ name: "admin-connections", capability: "manage_users", screen: "settings" }, getConnections);
