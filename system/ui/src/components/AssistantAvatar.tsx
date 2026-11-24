import { ButterflyBot } from "./ButterflyBot";
import { Heron } from "./Heron";

// The assistant can look like a heron ("Airone") or a butterfly ("Farfalla"). Chosen from the bell menu.
export type AvatarKind = "heron" | "butterfly";
export type AvatarMood = "idle" | "thinking" | "happy";

export const AVATAR_NAME: Record<AvatarKind, string> = { heron: "Airone", butterfly: "Farfalla" };

export function AssistantAvatar({ kind, size, mood }: { kind: AvatarKind; size?: number; mood?: AvatarMood }) {
  return kind === "butterfly" ? <ButterflyBot size={size} mood={mood} /> : <Heron size={size} mood={mood} />;
}
