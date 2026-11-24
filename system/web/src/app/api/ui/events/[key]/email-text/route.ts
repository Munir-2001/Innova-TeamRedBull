import { getEventEmailText, uiRoute } from "@/lib/ui-api";

export const GET = uiRoute({ name: "event-email-text", screen: "event" }, getEventEmailText);
