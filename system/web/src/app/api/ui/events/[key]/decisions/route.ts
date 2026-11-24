import { getEventDecisions, postEventDecision, uiRoute } from "@/lib/ui-api";

export const GET = uiRoute({ name: "event-decisions", screen: "event" }, getEventDecisions);
export const POST = uiRoute({ name: "event-decision", method: "POST", capability: "act_on_events", screen: "event" }, postEventDecision);
