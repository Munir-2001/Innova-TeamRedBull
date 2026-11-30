import { postConfirmationAction, uiRoute } from "@/lib/ui-api";

export const POST = uiRoute({ name: "confirmation-record", method: "POST", capability: "act_on_events", screen: "confirmations" }, postConfirmationAction("record"));
