import { postEventDraftUse, uiRoute } from "@/lib/ui-api";

export const POST = uiRoute({ name: "event-draft-use", method: "POST", capability: "act_on_events", screen: "event" }, postEventDraftUse);
