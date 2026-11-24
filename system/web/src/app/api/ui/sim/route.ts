import { getSim, uiRoute } from "@/lib/ui-api";

export const GET = uiRoute({ name: "sim" }, getSim);
