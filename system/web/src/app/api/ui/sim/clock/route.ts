import { postSimClock, uiRoute } from "@/lib/ui-api";

export const POST = uiRoute({ name: "sim-clock", method: "POST" }, postSimClock);
