import { getConfirmationReply, uiRoute } from "@/lib/ui-api";

export const GET = uiRoute({ name: "confirmation-reply", capability: "act_on_events", screen: "confirmations" }, getConfirmationReply);
