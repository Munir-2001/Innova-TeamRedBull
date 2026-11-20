import { postEventAssistant, uiRoute } from "@/lib/ui-api";

export const POST = uiRoute({ name: "event-assistant", method: "POST", screen: "event" }, postEventAssistant);
