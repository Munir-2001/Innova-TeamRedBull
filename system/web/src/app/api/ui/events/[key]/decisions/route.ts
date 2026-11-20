import { getEventDecisions, postEventDecision, uiRoute } from "@/lib/ui-api";

export const GET = uiRoute({ name: "event-decisions" }, getEventDecisions);
export const POST = uiRoute({ name: "event-decision", method: "POST", capability: "act_on_events" }, postEventDecision);
