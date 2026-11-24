import { getEventLinks, uiRoute } from "@/lib/ui-api";

export const GET = uiRoute({ name: "event-links", screen: "event" }, getEventLinks);
