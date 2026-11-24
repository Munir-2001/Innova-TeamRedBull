import { getSuppliers, uiRoute } from "@/lib/ui-api";

export const GET = uiRoute({ name: "suppliers", screen: "suppliers" }, getSuppliers);
