import { getDayDecisions, uiRoute } from "@/lib/ui-api";

export const GET = uiRoute({ name: "day-decisions", screen: "today" }, getDayDecisions);
