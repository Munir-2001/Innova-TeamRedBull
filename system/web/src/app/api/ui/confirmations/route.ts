import { getConfirmations, uiRoute } from "@/lib/ui-api";

export const GET = uiRoute({ name: "confirmations", screen: "confirmations" }, getConfirmations);
