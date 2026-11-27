import { postConfirmationReplyUse, uiRoute } from "@/lib/ui-api";

export const POST = uiRoute({ name: "confirmation-reply-use", method: "POST", capability: "act_on_events", screen: "confirmations" }, postConfirmationReplyUse);
