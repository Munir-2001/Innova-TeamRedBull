import { getEvents, uiRoute } from "@/lib/ui-api";

export const GET = uiRoute({ name: "events", screen: "today" }, getEvents);
