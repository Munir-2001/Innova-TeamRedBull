import { getArrivals, uiRoute } from "@/lib/ui-api";

// Supplier follow-up and Confirmations both read it; every role with those screens has "today".
export const GET = uiRoute({ name: "arrivals", screen: "today" }, getArrivals);
