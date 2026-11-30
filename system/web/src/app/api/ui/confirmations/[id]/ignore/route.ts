import { postConfirmationAction, uiRoute } from "@/lib/ui-api";

export const POST = uiRoute({ name: "confirmation-ignore", method: "POST", capability: "act_on_events", screen: "confirmations" }, postConfirmationAction("ignore"));
