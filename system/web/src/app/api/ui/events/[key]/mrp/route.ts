import { getEventMrp, uiRoute } from "@/lib/ui-api";

export const GET = uiRoute({ name: "event-mrp", screen: "event" }, getEventMrp);
