import { getDayStatus, uiRoute } from "@/lib/ui-api";

// every screen reads a day's run, Customer deliveries (sales) included: no screen check
export const GET = uiRoute({ name: "day-status" }, getDayStatus);
