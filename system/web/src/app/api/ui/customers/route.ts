import { getCustomers, uiRoute } from "@/lib/ui-api";

export const GET = uiRoute({ name: "customers", capability: "view_customers", screen: "customers" }, getCustomers);
