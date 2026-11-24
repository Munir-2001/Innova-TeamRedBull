import { getEventDraft, uiRoute } from "@/lib/ui-api";

export const GET = uiRoute({ name: "event-draft", capability: "act_on_events", screen: "event" }, getEventDraft);
